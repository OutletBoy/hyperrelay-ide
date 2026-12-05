"""S2.5-b Slice 1a -- Responses request assembly + SSE parse + stream entry.

Covers the shared OpenAI-compatible Responses handler (responses_stream.py):

* Task 2 -- request assembly: CC history -> Responses ``input`` items
  (system->instructions, user/assistant messages, AND the full tool-use
  round-trip: assistant tool_calls -> ``function_call`` items, tool results
  -> ``function_call_output`` items). Tool flattening to the Responses shape.
* Task 3 -- ``_build_responses_payload`` from a TurnContext.
* Task 4 -- SSE event -> StreamEvent normalization.
* Task 5 -- ``stream_responses`` end-to-end over a stubbed httpx SSE.

DOMINANT-RISK NOTE (spec Sec 2): a capable model migrates its ENTIRE turn to
the Responses API, so the request builder must round-trip function tools at
full Chat-Completions parity -- not just first-turn chat. The
``function_call`` / ``function_call_output`` cases below are that guard. The
Stable ``build_responses_input_items`` reference does not show them because
the Stable engine serializes tool history into strings; the Rebuild's typed
ledger projects structured ``tool_calls`` + ``role=tool`` messages that MUST
become Responses function-call items.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from server.engine_rebuild.stream_events import (
    InputTokensUsed,
    OutputTokensUsed,
    TextDelta,
    ThinkingDelta,
    ToolUseBlock,
    TurnError,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_turn_context(
    *,
    model_id: str = "grok-4",
    system: str = "S",
    user: str = "hi",
    tools: list[dict] | None = None,
    api_key: str = "test-key",
    provider: str | None = None,
):
    """Build a minimal TurnContext for the Responses handler tests.

    ``provider`` is an optional string override (e.g. ``"openai"``); when
    omitted, the provider is inferred from ``model_id`` via ``detect_provider``.
    """
    from server.engine_rebuild.model_router import ModelConfig, Provider, detect_provider
    from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
    from server.engine_rebuild.turn_handler import TurnContext

    from server.engine_rebuild import mode_state

    _provider = Provider(provider) if provider is not None else detect_provider(model_id)
    # webfinish H5: in-stream native search is sent only where a search runs
    # unasked (auto / bypass); these payload cases are pinned in auto. The approval
    # modes are covered in tests/test_webfinish_modes.py.
    mode_state.set_mode("responses-native-search", "auto")
    model_config = ModelConfig(
        model_id=model_id,
        provider=_provider,
        max_output_tokens=8192,
        supports_thinking=True,
        supports_vision=True,
        supports_effort=False,
        context_window=256_000,
    )
    return TurnContext(
        messages=({"role": "user", "content": user},),
        system_blocks=(system,) if system else (),
        enabled_tools=tuple(tools or ()),
        model_config=model_config,
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=None),
        effort_level=None,
        api_key=api_key,
        session_id="responses-native-search",
    )


# Module-level function-tool fixtures (reused across de-collision tests).
_WEB_SEARCH_FN_TOOL = {"name": "web_search", "description": "d", "parameters": {"type": "object"}}
_FILE_READ_FN_TOOL = {"name": "file_read", "description": "d", "parameters": {"type": "object"}}


async def _async_iter(items):
    for item in items:
        yield item


def _wire_mock_sse(mock_client, fixture_sse: str, status_code: int):
    """Make a patched httpx.AsyncClient stream the given SSE text back."""
    mock_response = MagicMock()
    mock_response.status_code = status_code
    mock_response.aiter_lines = lambda: _async_iter(fixture_sse.splitlines())
    mock_response.aread = AsyncMock(return_value=b"")

    mock_stream = MagicMock()
    mock_stream.__aenter__ = AsyncMock(return_value=mock_response)
    mock_stream.__aexit__ = AsyncMock(return_value=None)

    mock_client.return_value.__aenter__ = AsyncMock(return_value=mock_client.return_value)
    mock_client.return_value.__aexit__ = AsyncMock(return_value=None)
    mock_client.return_value.stream = MagicMock(return_value=mock_stream)


# ===========================================================================
# Task 2 -- request assembly
# ===========================================================================


def test_system_goes_to_instructions_user_and_assistant_to_items():
    from server.engine_rebuild.responses_stream import _cc_messages_to_responses_input

    cc = [
        {"role": "system", "content": "You are Grok."},
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
    ]
    instructions, items = _cc_messages_to_responses_input(cc)
    assert instructions == "You are Grok."
    assert items == [
        {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hi"}]},
        {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "hello"}]},
    ]


def test_multiple_system_blocks_concatenate():
    from server.engine_rebuild.responses_stream import _cc_messages_to_responses_input

    cc = [
        {"role": "system", "content": "A"},
        {"role": "system", "content": "B"},
        {"role": "user", "content": "go"},
    ]
    instructions, items = _cc_messages_to_responses_input(cc)
    assert instructions == "A\n\nB"
    assert items == [
        {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "go"}]},
    ]


def test_assistant_tool_calls_become_function_call_items():
    """Dominant-risk guard: assistant tool_calls -> top-level function_call items."""
    from server.engine_rebuild.responses_stream import _cc_messages_to_responses_input

    cc = [
        {"role": "user", "content": "read x.py"},
        {
            "role": "assistant",
            "content": "",  # tool-only assistant turn: MUST NOT be dropped
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": '{"path": "x.py"}'},
                }
            ],
        },
    ]
    _instructions, items = _cc_messages_to_responses_input(cc)
    assert items == [
        {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "read x.py"}]},
        {"type": "function_call", "call_id": "call_1", "name": "read_file", "arguments": '{"path": "x.py"}'},
    ]


def test_assistant_text_and_tool_calls_emit_both_items():
    from server.engine_rebuild.responses_stream import _cc_messages_to_responses_input

    cc = [
        {
            "role": "assistant",
            "content": "Let me check.",
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "ls", "arguments": "{}"}}
            ],
        },
    ]
    _instructions, items = _cc_messages_to_responses_input(cc)
    assert items == [
        {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Let me check."}]},
        {"type": "function_call", "call_id": "c1", "name": "ls", "arguments": "{}"},
    ]


def test_tool_result_becomes_function_call_output_item():
    """Dominant-risk guard: a role=tool result -> function_call_output (call_id correlated)."""
    from server.engine_rebuild.responses_stream import _cc_messages_to_responses_input

    cc = [{"role": "tool", "tool_call_id": "call_1", "content": "print('hi')"}]
    _instructions, items = _cc_messages_to_responses_input(cc)
    assert items == [
        {"type": "function_call_output", "call_id": "call_1", "output": "print('hi')"},
    ]


def test_empty_tool_result_still_emits_output_to_preserve_correlation():
    from server.engine_rebuild.responses_stream import _cc_messages_to_responses_input

    cc = [{"role": "tool", "tool_call_id": "call_9", "content": ""}]
    _instructions, items = _cc_messages_to_responses_input(cc)
    assert items == [
        {"type": "function_call_output", "call_id": "call_9", "output": ""},
    ]


def test_full_tool_use_round_trip_preserves_call_id_correlation():
    """The end-to-end multi-turn tool shape the live-verify exercises."""
    from server.engine_rebuild.responses_stream import _cc_messages_to_responses_input

    cc = [
        {"role": "system", "content": "S"},
        {"role": "user", "content": "read x.py"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "call_42", "type": "function", "function": {"name": "read_file", "arguments": '{"path":"x.py"}'}}
            ],
        },
        {"role": "tool", "tool_call_id": "call_42", "content": "print('hi')"},
        {"role": "user", "content": "thanks"},
    ]
    instructions, items = _cc_messages_to_responses_input(cc)
    assert instructions == "S"
    assert items == [
        {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "read x.py"}]},
        {"type": "function_call", "call_id": "call_42", "name": "read_file", "arguments": '{"path":"x.py"}'},
        {"type": "function_call_output", "call_id": "call_42", "output": "print('hi')"},
        {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "thanks"}]},
    ]


def test_multimodal_user_content_projects_text_and_image_parts():
    """List user content (Rebuild multimodal projection) -> input_text + input_image."""
    from server.engine_rebuild.responses_stream import _cc_messages_to_responses_input

    cc = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "describe"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
            ],
        },
    ]
    _instructions, items = _cc_messages_to_responses_input(cc)
    assert items == [
        {
            "type": "message",
            "role": "user",
            "content": [
                {"type": "input_text", "text": "describe"},
                {"type": "input_image", "image_url": "data:image/png;base64,AAAA"},
            ],
        },
    ]


def test_empty_user_message_is_skipped():
    from server.engine_rebuild.responses_stream import _cc_messages_to_responses_input

    cc = [{"role": "user", "content": ""}, {"role": "user", "content": "real"}]
    _instructions, items = _cc_messages_to_responses_input(cc)
    assert items == [
        {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "real"}]},
    ]


def test_tools_flatten_to_responses_shape():
    """A function tool without explicit strict -> strict:False (DEFECT-1 fix:
    default was True, causing OpenAI HTTP 400 for schemas missing additionalProperties)."""
    from server.engine_rebuild.responses_stream import _translate_tools_responses

    cc_tools = [{"type": "function", "function": {"name": "read", "description": "d", "parameters": {"type": "object"}}}]
    assert _translate_tools_responses(cc_tools) == [
        {"type": "function", "name": "read", "description": "d", "parameters": {"type": "object"}, "strict": False},
    ]


def test_no_tools_returns_none():
    from server.engine_rebuild.responses_stream import _translate_tools_responses

    assert _translate_tools_responses([]) is None


# ===========================================================================
# Task 3 -- payload builder
# ===========================================================================


def test_build_payload_has_responses_shape():
    from server.engine_rebuild import responses_stream as rs

    ctx = _make_turn_context(model_id="grok-4", system="S", user="hi", tools=[])
    payload = rs._build_responses_payload(ctx)

    assert payload["model"] == "grok-4"
    assert payload["instructions"] == "S"
    assert payload["input"] == [
        {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hi"}]},
    ]
    assert payload["stream"] is True
    assert "max_output_tokens" in payload
    # Responses uses `input`, NOT `messages` (Chat-Completions key).
    assert "messages" not in payload


def test_build_payload_omits_tools_when_none_enabled_non_capable():
    """Non-capable xAI (grok-3) + no function tools -> no tools key at all."""
    from server.engine_rebuild import responses_stream as rs

    ctx = _make_turn_context(model_id="grok-3", tools=[])
    payload = rs._build_responses_payload(ctx)
    assert "tools" not in payload


def test_build_payload_wraps_raw_engine_tools_into_responses_shape():
    """Raw engine schemas (name/description/parameters) -> Responses tool shape.

    Guards the raw->CC->Responses wrap: TurnContext.enabled_tools are NOT
    CC-shaped, so passing them straight to the CC-expecting flattener would
    silently drop every tool. Slice 1b also appends native search tools for
    grok-4, so we check by membership (not exact equality).
    """
    from server.engine_rebuild import responses_stream as rs

    raw_tool = {"name": "read_file", "description": "reads a file", "parameters": {"type": "object"}}
    ctx = _make_turn_context(tools=[raw_tool])
    payload = rs._build_responses_payload(ctx)

    expected_fn_tool = {
        "type": "function",
        "name": "read_file",
        "description": "reads a file",
        "parameters": {"type": "object"},
        "strict": False,  # DEFECT-1 fix: no-additionalProperties schema -> strict:False
    }
    assert expected_fn_tool in payload["tools"]
    # grok-4 also gets native search tools alongside the function tool
    tool_types = [t.get("type") for t in payload["tools"]]
    assert "web_search" in tool_types and "x_search" in tool_types


def test_build_payload_max_output_tokens_from_model_config():
    from server.engine_rebuild import responses_stream as rs

    ctx = _make_turn_context()
    payload = rs._build_responses_payload(ctx)
    assert payload["max_output_tokens"] == ctx.model_config.max_output_tokens


def test_build_payload_native_search_replaces_colliding_function_tool():
    """Capable xAI: native server-side search REPLACES the dispatched web_search.

    Regression for the grok-4 Responses 400 ``Duplicate tool names: web_search``.
    HyperRelay's OWN ``web_search`` FUNCTION tool (no xAI _PROVIDER_HANDLERS entry)
    and the native ``{type: web_search}`` cannot coexist -- xAI rejects the request.
    The merge drops any function tool whose name collides with a native tool type,
    then appends native; other function tools survive.
    """
    from server.engine_rebuild import responses_stream as rs

    web_search_fn = {"name": "web_search", "description": "d", "parameters": {"type": "object"}}
    file_read_fn = {"name": "file_read", "description": "d", "parameters": {"type": "object"}}
    ctx = _make_turn_context(model_id="grok-4", tools=[web_search_fn, file_read_fn])
    payload = rs._build_responses_payload(ctx)

    assert [t for t in payload["tools"] if t.get("name") == "web_search"] == []   # function dropped
    assert len([t for t in payload["tools"] if t.get("type") == "web_search"]) == 1  # native kept
    assert any(t.get("name") == "file_read" for t in payload["tools"])            # other fns survive
    ids = [t.get("name") for t in payload["tools"]] + [t.get("type") for t in payload["tools"]]
    assert ids.count("web_search") == 1   # NO duplicate -> no xAI 400


# ===========================================================================
# Task 4 -- SSE event -> StreamEvent normalization
# ===========================================================================


def test_output_text_delta_maps_to_textdelta():
    from server.engine_rebuild import responses_stream as rs

    events = rs._process_responses_event(
        {"type": "response.output_text.delta", "delta": "Hello"},
        {}, rs._UsageEmitter(),
    )
    assert events == [TextDelta(text="Hello")]


def test_empty_output_text_delta_is_ignored():
    from server.engine_rebuild import responses_stream as rs

    events = rs._process_responses_event(
        {"type": "response.output_text.delta", "delta": ""},
        {}, rs._UsageEmitter(),
    )
    assert events == []


def test_reasoning_text_delta_maps_to_thinkingdelta():
    from server.engine_rebuild import responses_stream as rs

    events = rs._process_responses_event(
        {"type": "response.reasoning_text.delta", "delta": "thinking..."},
        {}, rs._UsageEmitter(),
    )
    assert events == [ThinkingDelta(thinking="thinking...")]


def test_reasoning_summary_text_delta_also_maps_to_thinkingdelta():
    """The substring matcher must cover BOTH reasoning event names (Sec 14/Q4)."""
    from server.engine_rebuild import responses_stream as rs

    events = rs._process_responses_event(
        {"type": "response.reasoning_summary_text.delta", "delta": "summary"},
        {}, rs._UsageEmitter(),
    )
    assert events == [ThinkingDelta(thinking="summary")]


def test_completed_emits_usage_once():
    from server.engine_rebuild import responses_stream as rs

    u = rs._UsageEmitter()
    ev = rs._process_responses_event(
        {"type": "response.completed", "response": {"usage": {"input_tokens": 10, "output_tokens": 5}}},
        {}, u,
    )
    assert InputTokensUsed(tokens=10) in ev and OutputTokensUsed(tokens=5) in ev
    # Second response.completed -> one-shot guard -> no duplicate counters.
    assert rs._process_responses_event(
        {"type": "response.completed", "response": {"usage": {"input_tokens": 10, "output_tokens": 5}}},
        {}, u,
    ) == []


def test_function_call_lifecycle_emits_tool_use_block():
    from server.engine_rebuild import responses_stream as rs

    slots: dict = {}
    u = rs._UsageEmitter()
    assert rs._process_responses_event(
        {"type": "response.output_item.added", "output_index": 0,
         "item": {"type": "function_call", "call_id": "call_7", "name": "read_file"}},
        slots, u,
    ) == []
    assert rs._process_responses_event(
        {"type": "response.function_call_arguments.delta", "output_index": 0, "delta": '{"path":'},
        slots, u,
    ) == []
    assert rs._process_responses_event(
        {"type": "response.function_call_arguments.delta", "output_index": 0, "delta": '"x.py"}'},
        slots, u,
    ) == []
    ev = rs._process_responses_event(
        {"type": "response.output_item.done", "output_index": 0,
         "item": {"type": "function_call", "call_id": "call_7", "name": "read_file", "arguments": '{"path":"x.py"}'}},
        slots, u,
    )
    assert ev == [ToolUseBlock(tool_use_id="call_7", name="read_file", input={"path": "x.py"})]
    assert slots == {}, "slot must be popped after output_item.done flush"


def test_function_call_done_prefers_full_arguments_over_fragments():
    from server.engine_rebuild import responses_stream as rs

    slots: dict = {}
    u = rs._UsageEmitter()
    rs._process_responses_event(
        {"type": "response.output_item.added", "output_index": 0,
         "item": {"type": "function_call", "call_id": "c", "name": "f"}},
        slots, u,
    )
    rs._process_responses_event(
        {"type": "response.function_call_arguments.delta", "output_index": 0, "delta": "PARTIAL_GARBAGE"},
        slots, u,
    )
    ev = rs._process_responses_event(
        {"type": "response.output_item.done", "output_index": 0,
         "item": {"type": "function_call", "call_id": "c", "name": "f", "arguments": '{"ok": true}'}},
        slots, u,
    )
    assert ev == [ToolUseBlock(tool_use_id="c", name="f", input={"ok": True})]


def test_invalid_tool_args_emit_turnerror_before_tool_block():
    """Decode-failure contract parity with xai (SB-3.21): TurnError then ToolUseBlock(input={})."""
    from server.engine_rebuild import responses_stream as rs

    slots: dict = {}
    u = rs._UsageEmitter()
    rs._process_responses_event(
        {"type": "response.output_item.added", "output_index": 0,
         "item": {"type": "function_call", "call_id": "bad", "name": "t"}},
        slots, u,
    )
    rs._process_responses_event(
        {"type": "response.function_call_arguments.delta", "output_index": 0, "delta": "{not json"},
        slots, u,
    )
    # done WITHOUT a full `arguments` field -> falls back to the garbage fragments.
    ev = rs._process_responses_event(
        {"type": "response.output_item.done", "output_index": 0,
         "item": {"type": "function_call", "call_id": "bad", "name": "t"}},
        slots, u,
    )
    errors = [e for e in ev if isinstance(e, TurnError)]
    blocks = [e for e in ev if isinstance(e, ToolUseBlock)]
    assert len(errors) == 1
    assert errors[0].code == "tool_argument_decode_failed"
    assert errors[0].retriable is False
    assert len(blocks) == 1
    assert blocks[0].input == {}
    assert blocks[0].tool_use_id == "bad"
    assert ev.index(errors[0]) < ev.index(blocks[0])


def test_completed_defensively_flushes_unfinished_tool_slot():
    from server.engine_rebuild import responses_stream as rs

    slots: dict = {}
    u = rs._UsageEmitter()
    rs._process_responses_event(
        {"type": "response.output_item.added", "output_index": 0,
         "item": {"type": "function_call", "call_id": "c2", "name": "g"}},
        slots, u,
    )
    rs._process_responses_event(
        {"type": "response.function_call_arguments.delta", "output_index": 0, "delta": '{"a": 1}'},
        slots, u,
    )
    ev = rs._process_responses_event(
        {"type": "response.completed", "response": {"usage": {"input_tokens": 3, "output_tokens": 4}}},
        slots, u,
    )
    tool_blocks = [e for e in ev if isinstance(e, ToolUseBlock)]
    assert tool_blocks == [ToolUseBlock(tool_use_id="c2", name="g", input={"a": 1})]
    assert InputTokensUsed(tokens=3) in ev and OutputTokensUsed(tokens=4) in ev
    assert slots == {}


def test_parallel_function_calls_flush_independently():
    from server.engine_rebuild import responses_stream as rs

    slots: dict = {}
    u = rs._UsageEmitter()
    for idx, (cid, name) in enumerate([("a", "t1"), ("b", "t2")]):
        rs._process_responses_event(
            {"type": "response.output_item.added", "output_index": idx,
             "item": {"type": "function_call", "call_id": cid, "name": name}},
            slots, u,
        )
    ev0 = rs._process_responses_event(
        {"type": "response.output_item.done", "output_index": 0,
         "item": {"type": "function_call", "call_id": "a", "name": "t1", "arguments": "{}"}},
        slots, u,
    )
    ev1 = rs._process_responses_event(
        {"type": "response.output_item.done", "output_index": 1,
         "item": {"type": "function_call", "call_id": "b", "name": "t2", "arguments": "{}"}},
        slots, u,
    )
    assert ev0 == [ToolUseBlock(tool_use_id="a", name="t1", input={})]
    assert ev1 == [ToolUseBlock(tool_use_id="b", name="t2", input={})]


def test_unknown_event_returns_empty():
    from server.engine_rebuild import responses_stream as rs

    assert rs._process_responses_event(
        {"type": "response.created", "response": {}}, {}, rs._UsageEmitter(),
    ) == []


# ===========================================================================
# Task 5 -- stream_responses entry point
# ===========================================================================

import json as _json  # noqa: E402  (test-local SSE builder)


def _sse(*events) -> str:
    lines = [f"data: {_json.dumps(e)}" for e in events]
    lines.append("data: [DONE]")
    return "\n".join(lines)


@pytest.mark.asyncio
async def test_stream_responses_yields_text_then_usage():
    from server.engine_rebuild.responses_stream import stream_responses

    sse = _sse(
        {"type": "response.output_text.delta", "delta": "Hello"},
        {"type": "response.completed", "response": {"usage": {"input_tokens": 12, "output_tokens": 7}}},
    )
    ctx = _make_turn_context()
    events = []
    with patch("server.engine_rebuild.responses_stream.httpx.AsyncClient") as mock_client:
        _wire_mock_sse(mock_client, sse, status_code=200)
        async for event in stream_responses(ctx):
            events.append(event)

    assert TextDelta(text="Hello") in events
    assert InputTokensUsed(tokens=12) in events
    assert OutputTokensUsed(tokens=7) in events
    assert len([e for e in events if isinstance(e, InputTokensUsed)]) == 1


@pytest.mark.asyncio
async def test_stream_responses_thinking_precedes_text():
    from server.engine_rebuild.responses_stream import stream_responses

    sse = _sse(
        {"type": "response.reasoning_text.delta", "delta": "hmm"},
        {"type": "response.output_text.delta", "delta": "Answer"},
        {"type": "response.completed", "response": {"usage": {"input_tokens": 1, "output_tokens": 1}}},
    )
    ctx = _make_turn_context()
    events = []
    with patch("server.engine_rebuild.responses_stream.httpx.AsyncClient") as mock_client:
        _wire_mock_sse(mock_client, sse, status_code=200)
        async for event in stream_responses(ctx):
            events.append(event)

    thinking = [i for i, e in enumerate(events) if isinstance(e, ThinkingDelta)]
    text = [i for i, e in enumerate(events) if isinstance(e, TextDelta)]
    assert thinking and text
    assert max(thinking) < min(text)


@pytest.mark.asyncio
async def test_stream_responses_emits_tool_use_block():
    from server.engine_rebuild.responses_stream import stream_responses

    sse = _sse(
        {"type": "response.output_item.added", "output_index": 0,
         "item": {"type": "function_call", "call_id": "call_1", "name": "read_file"}},
        {"type": "response.function_call_arguments.delta", "output_index": 0, "delta": '{"path": "a.py"}'},
        {"type": "response.output_item.done", "output_index": 0,
         "item": {"type": "function_call", "call_id": "call_1", "name": "read_file", "arguments": '{"path": "a.py"}'}},
        {"type": "response.completed", "response": {"usage": {"input_tokens": 2, "output_tokens": 3}}},
    )
    ctx = _make_turn_context()
    events = []
    with patch("server.engine_rebuild.responses_stream.httpx.AsyncClient") as mock_client:
        _wire_mock_sse(mock_client, sse, status_code=200)
        async for event in stream_responses(ctx):
            events.append(event)

    blocks = [e for e in events if isinstance(e, ToolUseBlock)]
    assert blocks == [ToolUseBlock(tool_use_id="call_1", name="read_file", input={"path": "a.py"})]


@pytest.mark.asyncio
async def test_stream_responses_missing_api_key_raises():
    from server.engine_rebuild.responses_stream import stream_responses

    ctx = _make_turn_context(api_key="")
    with pytest.raises(TurnError) as exc_info:
        async for _ in stream_responses(ctx):
            pass
    assert exc_info.value.code == "missing_api_key"
    assert exc_info.value.retriable is False


@pytest.mark.asyncio
async def test_stream_responses_http_403_surfaces_upstream_body():
    """The error-instrumentation requirement (spec Sec 4 / 5a36445 lesson):
    the upstream error body MUST appear in the TurnError, not a generic label."""
    from server.engine_rebuild.responses_stream import stream_responses

    err_body = b'{"error": {"message": "incorrect API key AQ.redacted"}}'
    ctx = _make_turn_context()
    with patch("server.engine_rebuild.responses_stream.httpx.AsyncClient") as mock_client:
        _wire_mock_sse(mock_client, "", status_code=403)
        mock_client.return_value.stream.return_value.__aenter__.return_value.aread = AsyncMock(
            return_value=err_body,
        )
        with pytest.raises(TurnError) as exc_info:
            async for _ in stream_responses(ctx):
                pass

    err = exc_info.value
    assert err.code == "auth_error"
    assert err.retriable is False
    assert "incorrect API key" in err.message, (
        "the upstream error body must be surfaced in the TurnError message"
    )


@pytest.mark.asyncio
async def test_stream_responses_http_429_is_retriable():
    from server.engine_rebuild.responses_stream import stream_responses

    ctx = _make_turn_context()
    with patch("server.engine_rebuild.responses_stream.httpx.AsyncClient") as mock_client:
        _wire_mock_sse(mock_client, "", status_code=429)
        mock_client.return_value.stream.return_value.__aenter__.return_value.aread = AsyncMock(
            return_value=b'{"error": {"message": "rate limit"}}',
        )
        with pytest.raises(TurnError) as exc_info:
            async for _ in stream_responses(ctx):
                pass

    assert exc_info.value.code == "rate_limited"
    assert exc_info.value.retriable is True


# ===========================================================================
# Task 2 (Slice 1b-core) -- native search tools in the Responses payload
#
# Capable xAI (grok-4/grok-code) must carry {"type":"web_search"} AND
# {"type":"x_search"} in the payload's "tools" list alongside any function
# tools (Stable xai.py:223-227 "hybrid tools: native + client" pattern).
# Non-capable xAI (grok-3) must carry NEITHER.
# ===========================================================================


def test_capable_xai_payload_includes_native_search_tools():
    """grok-4 payload carries both native search tool entries (Q4-verified names)."""
    from server.engine_rebuild import responses_stream as rs

    ctx = _make_turn_context(model_id="grok-4", tools=[])
    types = [t.get("type") for t in rs._build_responses_payload(ctx).get("tools", [])]
    assert "web_search" in types and "x_search" in types


def test_non_capable_xai_payload_has_no_native_search():
    """grok-3 payload carries no native search tools."""
    from server.engine_rebuild import responses_stream as rs

    ctx = _make_turn_context(model_id="grok-3", tools=[])
    types = [t.get("type") for t in rs._build_responses_payload(ctx).get("tools", [])]
    assert "web_search" not in types and "x_search" not in types


# ===========================================================================
# Slice 1b-RENDER -- Task 1: typed streaming-search events
#
# Three frozen dataclasses carry xAI's native search render data through the
# strict SSE catalog: WebSearchStart/End (the live search-activity card query)
# and Citations (the deduped Sources footer).
# ===========================================================================


def test_web_search_start_carries_query():
    from server.engine_rebuild.stream_events import WebSearchStart

    assert WebSearchStart(query="weather in NYC").query == "weather in NYC"


def test_web_search_end_carries_query():
    from server.engine_rebuild.stream_events import WebSearchEnd

    assert WebSearchEnd(query="weather in NYC").query == "weather in NYC"


def test_citations_carries_sources_list():
    from server.engine_rebuild.stream_events import Citations

    sources = [{"url": "https://a.test", "title": "A", "index": 1}]
    assert Citations(sources=sources).sources == sources


def test_web_search_events_are_frozen():
    """Frozen-dataclass parity with every other StreamEvent (immutability)."""
    import dataclasses

    from server.engine_rebuild.stream_events import (
        Citations,
        WebSearchEnd,
        WebSearchStart,
    )

    with pytest.raises(dataclasses.FrozenInstanceError):
        WebSearchStart(query="q").query = "z"
    with pytest.raises(dataclasses.FrozenInstanceError):
        WebSearchEnd(query="q").query = "z"
    with pytest.raises(dataclasses.FrozenInstanceError):
        Citations(sources=[]).sources = [{"url": "u"}]


def test_web_search_events_are_in_stream_event_union():
    """The three render events must be members of the StreamEvent union so
    the strict catalog + serializer accept them (else format_sse_event raises)."""
    import typing

    from server.engine_rebuild import stream_events as se

    members = set(typing.get_args(se.StreamEvent))
    assert {se.WebSearchStart, se.WebSearchEnd, se.Citations} <= members


# ===========================================================================
# Slice 1b-RENDER -- Task 2: SSE catalog registration
#
# The strict catalog is the single source of truth for wire names. The
# catalog<->frontend parity test reads these wire names; they MUST match the
# frontend _routeEvent cases EXACTLY (web_search_start / web_search_end /
# citations).
# ===========================================================================


def test_catalog_maps_web_search_events_to_exact_wire_names():
    from server.engine_rebuild.sse_event_catalog import WireEventCatalog
    from server.engine_rebuild.stream_events import (
        Citations,
        WebSearchEnd,
        WebSearchStart,
    )

    assert WireEventCatalog.wire_name_for(WebSearchStart) == "web_search_start"
    assert WireEventCatalog.wire_name_for(WebSearchEnd) == "web_search_end"
    assert WireEventCatalog.wire_name_for(Citations) == "citations"


def test_catalog_web_search_payload_schemas_match_frontend_reader():
    """Payload schemas must declare the exact keys web-search.js reads:
    WebSearchStart/End -> {query}; Citations -> {sources:[{url,title,index}]}."""
    from server.engine_rebuild.sse_event_catalog import WireEventCatalog

    by_name = {e["name"]: e for e in WireEventCatalog.json_schema()["events"]}

    assert by_name["web_search_start"]["payload_schema"]["required"] == ["query"]
    assert by_name["web_search_end"]["payload_schema"]["required"] == ["query"]

    cit_schema = by_name["citations"]["payload_schema"]
    assert cit_schema["required"] == ["sources"]
    source_props = cit_schema["properties"]["sources"]["items"]["properties"]
    assert set(source_props) == {"url", "title", "index"}
    assert source_props["index"]["type"] == "integer"


# ===========================================================================
# Slice 1b-RENDER -- Task 3: payload serialization
#
# Serialized payloads must match web-search.js readers EXACTLY: a near-miss
# (e.g. nesting sources under a "citations" key) passes the NAME-level parity
# gate but breaks the card. These are the schema-truth assertions.
# ===========================================================================


def test_serialize_web_search_start():
    from server.engine_rebuild.sse_format import _serialize_payload
    from server.engine_rebuild.stream_events import WebSearchStart

    assert _serialize_payload(WebSearchStart(query="q")) == {"query": "q"}


def test_serialize_web_search_end():
    from server.engine_rebuild.sse_format import _serialize_payload
    from server.engine_rebuild.stream_events import WebSearchEnd

    assert _serialize_payload(WebSearchEnd(query="q")) == {"query": "q"}


def test_serialize_citations_exact_shape():
    from server.engine_rebuild.sse_format import _serialize_payload
    from server.engine_rebuild.stream_events import Citations

    sources = [{"url": "https://a.test", "title": "A", "index": 1}]
    out = _serialize_payload(Citations(sources=sources))
    # The frontend reads event.sources (NOT event.citations.sources).
    assert out == {"sources": [{"url": "https://a.test", "title": "A", "index": 1}]}


def test_format_sse_event_round_trips_web_search_events():
    """End-to-end through the public formatter -- proves wire_name lookup AND
    serialize branch BOTH exist (the strict catalog would otherwise raise)."""
    from server.engine_rebuild.sse_format import format_sse_event
    from server.engine_rebuild.stream_events import (
        Citations,
        WebSearchEnd,
        WebSearchStart,
    )

    assert format_sse_event(WebSearchStart(query="q")).startswith("event: web_search_start\n")
    assert format_sse_event(WebSearchEnd(query="q")).startswith("event: web_search_end\n")
    cit_frame = format_sse_event(Citations(sources=[{"url": "u", "title": "t", "index": 1}]))
    assert cit_frame.startswith("event: citations\n")
    assert '"sources":[{"url":"u","title":"t","index":1}]' in cit_frame


# ===========================================================================
# Slice 1b-RENDER -- Task 4: emit web-search events + citations from the parser
#
# web_search_call is a SERVER-SIDE NATIVE item -- it must NOT enter the
# _ToolSlot function-call path (routing it there re-triggers the dispatch /
# re-collection problem the streaming-card decision exists to avoid).
# url_citation annotations are deduped by URL (first occurrence wins,
# preserving provider relevance order), 1-based-indexed, and emitted as ONE
# Citations event at response.completed.
# ===========================================================================


def test_web_search_call_added_emits_web_search_start():
    from server.engine_rebuild import responses_stream as rs
    from server.engine_rebuild.stream_events import WebSearchStart

    slots: dict = {}
    ev = rs._process_responses_event(
        {"type": "response.output_item.added", "output_index": 1,
         "item": {"type": "web_search_call", "id": "ws_1", "status": "in_progress",
                  "query": "weather in NYC"}},
        slots, rs._UsageEmitter(),
    )
    assert ev == [WebSearchStart(query="weather in NYC")]
    assert slots == {}, "web_search_call must NOT open a _ToolSlot"


def test_web_search_call_done_emits_web_search_end():
    from server.engine_rebuild import responses_stream as rs
    from server.engine_rebuild.stream_events import WebSearchEnd

    slots: dict = {}
    ev = rs._process_responses_event(
        {"type": "response.output_item.done", "output_index": 1,
         "item": {"type": "web_search_call", "id": "ws_1", "status": "completed",
                  "query": "weather in NYC"}},
        slots, rs._UsageEmitter(),
    )
    assert ev == [WebSearchEnd(query="weather in NYC")]
    assert slots == {}, "web_search_call must NOT open a _ToolSlot"


def test_web_search_query_read_from_action_when_no_top_level():
    """xAI/OpenAI may nest the term under action.query; the extractor falls back."""
    from server.engine_rebuild import responses_stream as rs
    from server.engine_rebuild.stream_events import WebSearchStart

    ev = rs._process_responses_event(
        {"type": "response.output_item.added", "output_index": 0,
         "item": {"type": "web_search_call", "status": "searching",
                  "action": {"type": "search", "query": "from action"}}},
        {}, rs._UsageEmitter(),
    )
    assert ev == [WebSearchStart(query="from action")]


def test_web_search_call_missing_query_yields_empty_string():
    from server.engine_rebuild import responses_stream as rs
    from server.engine_rebuild.stream_events import WebSearchStart

    ev = rs._process_responses_event(
        {"type": "response.output_item.added", "output_index": 0,
         "item": {"type": "web_search_call", "status": "in_progress"}},
        {}, rs._UsageEmitter(),
    )
    assert ev == [WebSearchStart(query="")]


def test_url_citations_emit_single_citations_event_at_completed():
    """Annotations on a streamed output_text message -> ONE Citations at
    response.completed, 1-based indexed in provider relevance order."""
    from server.engine_rebuild import responses_stream as rs
    from server.engine_rebuild.stream_events import Citations

    slots: dict = {}
    u = rs._UsageEmitter()
    acc: list = []

    # Streamed assistant message carrying two distinct url_citation annotations.
    assert rs._process_responses_event(
        {"type": "response.output_item.done", "output_index": 0,
         "item": {"type": "message", "role": "assistant", "content": [
             {"type": "output_text", "text": "Sunny then rain.",
              "annotations": [
                  {"type": "url_citation", "url": "https://a.test", "title": "A",
                   "start_index": 0, "end_index": 5},
                  {"type": "url_citation", "url": "https://b.test", "title": "B",
                   "start_index": 6, "end_index": 11},
              ]}]}},
        slots, u, acc,
    ) == []  # no immediate emit; Citations defer to response.completed

    ev = rs._process_responses_event(
        {"type": "response.completed", "response": {"usage": {"input_tokens": 1, "output_tokens": 1}}},
        slots, u, acc,
    )
    citations = [e for e in ev if isinstance(e, Citations)]
    assert len(citations) == 1
    assert citations[0].sources == [
        {"url": "https://a.test", "title": "A", "index": 1},
        {"url": "https://b.test", "title": "B", "index": 2},
    ]


def test_url_citations_dedup_by_url_single_entry():
    """LA-required (folded at 976d345): N annotations to the SAME url -> ONE source.

    Mirrors anthropic_native_search._project_sources + Stable
    normalize_openai_citations: first occurrence wins, later dupes dropped."""
    from server.engine_rebuild import responses_stream as rs
    from server.engine_rebuild.stream_events import Citations

    slots: dict = {}
    u = rs._UsageEmitter()
    acc: list = []
    rs._process_responses_event(
        {"type": "response.output_item.done", "output_index": 0,
         "item": {"type": "message", "role": "assistant", "content": [
             {"type": "output_text", "text": "x",
              "annotations": [
                  {"type": "url_citation", "url": "https://same.test", "title": "First",
                   "start_index": 0, "end_index": 1},
                  {"type": "url_citation", "url": "https://same.test", "title": "Second",
                   "start_index": 2, "end_index": 3},
              ]}]}},
        slots, u, acc,
    )
    ev = rs._process_responses_event(
        {"type": "response.completed", "response": {}},
        slots, u, acc,
    )
    citations = [e for e in ev if isinstance(e, Citations)]
    assert len(citations) == 1
    assert citations[0].sources == [
        {"url": "https://same.test", "title": "First", "index": 1},
    ], "same url across N spans -> exactly ONE entry, first title wins"


def test_citations_extracted_from_completed_response_output():
    """Stable-parity path: annotations may live only on the final response
    object's output[] (response.completed), not on a streamed message item."""
    from server.engine_rebuild import responses_stream as rs
    from server.engine_rebuild.stream_events import Citations

    acc: list = []
    ev = rs._process_responses_event(
        {"type": "response.completed", "response": {
            "usage": {"input_tokens": 2, "output_tokens": 2},
            "output": [
                {"type": "message", "role": "assistant", "content": [
                    {"type": "output_text", "text": "grounded",
                     "annotations": [
                         {"type": "url_citation", "url": "https://c.test", "title": "C",
                          "start_index": 0, "end_index": 8},
                     ]}]}],
        }},
        {}, rs._UsageEmitter(), acc,
    )
    citations = [e for e in ev if isinstance(e, Citations)]
    assert citations and citations[0].sources == [
        {"url": "https://c.test", "title": "C", "index": 1},
    ]


def test_no_citations_event_when_no_annotations():
    from server.engine_rebuild import responses_stream as rs
    from server.engine_rebuild.stream_events import Citations

    acc: list = []
    ev = rs._process_responses_event(
        {"type": "response.completed", "response": {"usage": {"input_tokens": 1, "output_tokens": 1}}},
        {}, rs._UsageEmitter(), acc,
    )
    assert [e for e in ev if isinstance(e, Citations)] == []


def test_non_url_citation_annotations_ignored():
    """Only type == 'url_citation' annotations contribute sources."""
    from server.engine_rebuild import responses_stream as rs
    from server.engine_rebuild.stream_events import Citations

    acc: list = []
    rs._process_responses_event(
        {"type": "response.output_item.done", "output_index": 0,
         "item": {"type": "message", "content": [
             {"type": "output_text", "text": "x", "annotations": [
                 {"type": "file_citation", "file_id": "f1"},
             ]}]}},
        {}, rs._UsageEmitter(), acc,
    )
    ev = rs._process_responses_event(
        {"type": "response.completed", "response": {}}, {}, rs._UsageEmitter(), acc,
    )
    assert [e for e in ev if isinstance(e, Citations)] == []


# ---------------------------------------------------------------------------
# 1b-render-titles: numeric / empty xAI citation titles -> hostname fallback
# ---------------------------------------------------------------------------
# xAI's Responses url_citation annotations carry NUMERIC titles ("1".."6")
# rather than page titles -- a divergence from OpenAI on the same API. The
# Sec 14/Q4-verified annotation shape is url/title/start_index/end_index, so
# `title` IS the only title-bearing field (no alternative real-title key to
# read). A hostname fallback when that field is empty-or-numeric is therefore
# the best-available normalization (Sec 4.6 advancement); OpenAI's genuine
# titles are non-numeric and pass through untouched.


def test_numeric_citation_title_falls_back_to_hostname_without_www():
    """A purely numeric xAI title ("1") -> the URL hostname, www. stripped."""
    from server.engine_rebuild import responses_stream as rs

    sources = rs._project_citation_sources([
        {"type": "url_citation", "url": "https://www.example.com/p", "title": "1",
         "start_index": 0, "end_index": 1},
    ])
    assert sources == [
        {"url": "https://www.example.com/p", "title": "example.com", "index": 1},
    ]


def test_empty_citation_title_falls_back_to_hostname():
    """An empty title -> the URL hostname (no www. prefix to strip here)."""
    from server.engine_rebuild import responses_stream as rs

    sources = rs._project_citation_sources([
        {"type": "url_citation", "url": "https://news.ycombinator.com/x", "title": "",
         "start_index": 0, "end_index": 1},
    ])
    assert sources == [
        {"url": "https://news.ycombinator.com/x",
         "title": "news.ycombinator.com", "index": 1},
    ]


def test_real_citation_title_preserved_unchanged():
    """A genuine page title (OpenAI behavior) passes through untouched -- the
    fallback must NOT over-reach onto non-numeric, non-empty titles."""
    from server.engine_rebuild import responses_stream as rs

    sources = rs._project_citation_sources([
        {"type": "url_citation", "url": "https://example.org/a",
         "title": "Real Page Title", "start_index": 0, "end_index": 1},
    ])
    assert sources == [
        {"url": "https://example.org/a", "title": "Real Page Title", "index": 1},
    ]


def test_numeric_title_with_hostless_url_falls_back_to_raw_url_no_crash():
    """A malformed / hostname-less URL with a numeric title degrades gracefully
    to the raw URL string -- never empty, never raises."""
    from server.engine_rebuild import responses_stream as rs

    sources = rs._project_citation_sources([
        {"type": "url_citation", "url": "not-a-valid-url", "title": "2",
         "start_index": 0, "end_index": 1},
    ])
    assert sources == [
        {"url": "not-a-valid-url", "title": "not-a-valid-url", "index": 1},
    ]


@pytest.mark.asyncio
async def test_stream_responses_end_to_end_search_render():
    """Full transport: web_search_call lifecycle + url_citation annotations ->
    WebSearchStart, WebSearchEnd, and a single Citations on the wire."""
    from server.engine_rebuild.responses_stream import stream_responses
    from server.engine_rebuild.stream_events import (
        Citations,
        WebSearchEnd,
        WebSearchStart,
    )

    sse = _sse(
        {"type": "response.output_item.added", "output_index": 0,
         "item": {"type": "web_search_call", "id": "ws_1", "status": "in_progress",
                  "query": "grok news"}},
        {"type": "response.output_item.done", "output_index": 0,
         "item": {"type": "web_search_call", "id": "ws_1", "status": "completed",
                  "query": "grok news"}},
        {"type": "response.output_text.delta", "delta": "Here is the news."},
        {"type": "response.output_item.done", "output_index": 1,
         "item": {"type": "message", "role": "assistant", "content": [
             {"type": "output_text", "text": "Here is the news.",
              "annotations": [
                  {"type": "url_citation", "url": "https://n.test", "title": "N",
                   "start_index": 0, "end_index": 4},
              ]}]}},
        {"type": "response.completed", "response": {"usage": {"input_tokens": 5, "output_tokens": 6}}},
    )
    ctx = _make_turn_context(model_id="grok-4")
    events = []
    with patch("server.engine_rebuild.responses_stream.httpx.AsyncClient") as mock_client:
        _wire_mock_sse(mock_client, sse, status_code=200)
        async for event in stream_responses(ctx):
            events.append(event)

    assert WebSearchStart(query="grok news") in events
    assert WebSearchEnd(query="grok news") in events
    cits = [e for e in events if isinstance(e, Citations)]
    assert len(cits) == 1
    assert cits[0].sources == [{"url": "https://n.test", "title": "N", "index": 1}]
    # Lifecycle order: Start precedes End precedes Citations.
    i_start = events.index(WebSearchStart(query="grok news"))
    i_end = events.index(WebSearchEnd(query="grok news"))
    i_cit = events.index(cits[0])
    assert i_start < i_end < i_cit


# ===========================================================================
# Slice 2 -- Task 1: OpenAI native tool + de-collision in the payload builder
# ===========================================================================


def test_capable_openai_payload_has_web_search_not_x_search():
    """gpt-5.1 payload carries native web_search but NOT x_search (xAI-only)."""
    from server.engine_rebuild import responses_stream as rs

    ctx = _make_turn_context(model_id="gpt-5.1", provider="openai", system="S", user="hi", tools=[])
    types = [t.get("type") for t in rs._build_responses_payload(ctx).get("tools", [])]
    assert "web_search" in types and "x_search" not in types


def test_non_capable_openai_payload_has_no_native_search():
    """gpt-4o (non-Responses) carries no native search tools."""
    from server.engine_rebuild import responses_stream as rs

    ctx = _make_turn_context(model_id="gpt-4o", provider="openai", system="S", user="hi", tools=[])
    payload = rs._build_responses_payload(ctx)
    assert "tools" not in payload or all(
        t.get("type") != "web_search" for t in payload.get("tools", []))


def test_openai_native_search_replaces_colliding_function_tool():
    """The SEALED de-collision is provider-generic: OpenAI native web_search
    collides by name with HyperRelay's dispatched web_search function tool ->
    the function tool drops.

    DISCRIMINATING FORM (plan constraint): ids = names + types; count == 1
    fails on regression (count == 2 -> duplicate error). Do NOT use
    ``t.get("type") or t.get("name")`` -- "function" is truthy, so the
    function NAME is never counted and the test cannot fail on a de-collision
    regression."""
    from server.engine_rebuild import responses_stream as rs

    ctx = _make_turn_context(
        model_id="gpt-5.1", provider="openai", system="S", user="hi",
        tools=[_WEB_SEARCH_FN_TOOL, _FILE_READ_FN_TOOL],
    )
    payload_tools = rs._build_responses_payload(ctx)["tools"]
    ids = [t.get("name") for t in payload_tools] + [t.get("type") for t in payload_tools]
    assert ids.count("web_search") == 1                        # function dropped, native kept
    assert not any(
        t.get("type") == "function" and t.get("name") == "web_search"
        for t in payload_tools
    )                                                          # explicit: no colliding fn tool
    assert any(t.get("name") == "file_read" for t in payload_tools)  # non-colliding survives


# ===========================================================================
# Slice 2 -- Task 2: assistant LIST content + pipeline inheritance proof
# ===========================================================================


def test_assistant_list_content_becomes_output_text():
    """Prior-turn assistant LIST content was silently dropped; Slice 2 fixes it."""
    from server.engine_rebuild import responses_stream as rs

    cc = [{"role": "assistant", "content": [
        {"type": "text", "text": "first"}, {"type": "text", "text": "second"}]}]
    _instr, items = rs._cc_messages_to_responses_input(cc)
    msg = [it for it in items if it.get("type") == "message" and it["role"] == "assistant"]
    assert len(msg) == 1
    assert msg[0]["content"] == [
        {"type": "output_text", "text": "first"},
        {"type": "output_text", "text": "second"},
    ]


def test_assistant_string_content_still_works():
    """Existing string path must not regress after adding list support."""
    from server.engine_rebuild import responses_stream as rs

    cc = [{"role": "assistant", "content": "hello"}]
    _instr, items = rs._cc_messages_to_responses_input(cc)
    msg = [it for it in items if it.get("type") == "message" and it["role"] == "assistant"]
    assert msg[0]["content"] == [{"type": "output_text", "text": "hello"}]


# PIPELINE INHERITANCE PROOF (layers 5+6b ride the SAME event types, provider-agnostic):
# OpenAI's web_search_call uses status="searching"/"completed" which matches
# _web_search_event's mapping -> WebSearchStart/WebSearchEnd without a status adapter.
# url_citation annotations carry the same top-level url/title shape as xAI.

def test_openai_web_search_call_emits_start_end():
    """OpenAI status strings ("searching"/"completed") match the existing mapping."""
    from server.engine_rebuild import responses_stream as rs
    from server.engine_rebuild.stream_events import WebSearchEnd, WebSearchStart

    slots, usage = {}, rs._UsageEmitter()
    added = {
        "type": "response.output_item.added",
        "item": {"type": "web_search_call", "status": "searching", "action": {"query": "q"}},
    }
    done = {
        "type": "response.output_item.done",
        "item": {"type": "web_search_call", "status": "completed", "action": {"query": "q"}},
    }
    out = (rs._process_responses_event(added, slots, usage)
           + rs._process_responses_event(done, slots, usage))
    assert any(isinstance(e, WebSearchStart) for e in out)
    assert any(isinstance(e, WebSearchEnd) for e in out)


def test_openai_url_citation_becomes_dedup_citations():
    """OpenAI url_citation shape is top-level url/title -- dedup-by-url holds."""
    from server.engine_rebuild import responses_stream as rs
    from server.engine_rebuild.stream_events import Citations

    slots, usage, acc = {}, rs._UsageEmitter(), []
    msg_done = {
        "type": "response.output_item.done",
        "item": {"type": "message", "content": [{"type": "output_text", "annotations": [
            {"type": "url_citation", "url": "https://x.test/a", "title": "A"},
            {"type": "url_citation", "url": "https://x.test/a", "title": "A"},
        ]}]},
    }
    completed = {"type": "response.completed", "response": {"output": [], "usage": {}}}
    out = (rs._process_responses_event(msg_done, slots, usage, acc)
           + rs._process_responses_event(completed, slots, usage, acc))
    cites = [e for e in out if isinstance(e, Citations)]
    assert len(cites) == 1 and len(cites[0].sources) == 1   # dedup-by-url holds for OpenAI


# ===========================================================================
# DEFECT-1 fix -- OpenAI strict function-schema (HTTP 400)
#
# Oracle (mcp_bridge.py:89): strict:False is the safe default for tools that
# are NOT explicitly pre-authored strict (no additionalProperties:false + not
# all-required). OpenAI Responses API rejects strict:True when the schema
# lacks additionalProperties:false (HTTP 400 before any search fires).
# xAI is lenient on strict and is unaffected by the change.
# ===========================================================================


def test_non_strict_schema_tool_gets_strict_false():
    """DEFECT-1 core: a tool without additionalProperties:false / optional property
    must translate to strict:False -- OpenAI Responses API rejects strict:True
    on such a schema with HTTP 400 (verified live-smoke S1 / gpt-5.2)."""
    from server.engine_rebuild.responses_stream import _translate_tools_responses

    cc_tools = [{
        "type": "function",
        "function": {
            "name": "agent",
            "description": "dispatch an agent task",
            "parameters": {
                "type": "object",
                "properties": {
                    "task": {"type": "string"},
                    "context": {"type": "string"},  # optional -- NOT in required
                },
                "required": ["task"],
                # NO additionalProperties:false -> strict:True is invalid for OpenAI
            },
        },
    }]
    result = _translate_tools_responses(cc_tools)
    assert result is not None and len(result) == 1
    tool = result[0]
    assert tool["strict"] is False, (
        f"Expected strict:False for non-strict-compliant schema, got strict:{tool['strict']!r}. "
        "Oracle: mcp_bridge.py:89 uses strict:False for non-pre-authored tools."
    )


def test_explicit_strict_true_in_function_def_preserved():
    """A tool with explicit strict:True in its CC function block passes through
    unchanged -- pre-authored strict tools (e.g. HYPERRELAY_TOOLS) must survive."""
    from server.engine_rebuild.responses_stream import _translate_tools_responses

    cc_tools = [{
        "type": "function",
        "function": {
            "name": "pre_authored",
            "description": "d",
            "strict": True,
            "parameters": {
                "type": "object",
                "properties": {"x": {"type": "string"}},
                "required": ["x"],
                "additionalProperties": False,
            },
        },
    }]
    result = _translate_tools_responses(cc_tools)
    assert result is not None and result[0]["strict"] is True


def test_xai_no_regression_capable_payload_with_non_strict_tool():
    """DEFECT-1 xAI no-regression: after strict fix, capable xAI payload still
    translates function tools (strict:False) AND carries native search tools.
    xAI Responses API is lenient -- it ignores strict; the sealed xAI arc is
    unaffected."""
    from server.engine_rebuild import responses_stream as rs

    non_strict_tool = {
        "name": "file_read",
        "description": "read a file",
        "parameters": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": [],   # no required -> cannot be strict:True for OpenAI
        },
    }
    ctx = _make_turn_context(model_id="grok-4", tools=[non_strict_tool])
    payload = rs._build_responses_payload(ctx)

    fn_tools = [t for t in payload["tools"] if t.get("type") == "function"]
    assert len(fn_tools) == 1, "function tool must survive translation"
    assert fn_tools[0]["name"] == "file_read"
    assert fn_tools[0]["strict"] is False, (
        "xAI no-regression: strict:False must reach the payload (xAI ignores it; "
        "OpenAI would reject strict:True here)"
    )
    types = [t.get("type") for t in payload["tools"]]
    assert "web_search" in types and "x_search" in types, (
        "native xAI search tools must still be present after strict fix"
    )
