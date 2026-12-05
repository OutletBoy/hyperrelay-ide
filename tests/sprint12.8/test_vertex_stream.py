"""Sprint 12.8a -- Vertex AI provider normalizer tests."""
from __future__ import annotations

from pathlib import Path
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

# Repo root is parents[2] from tests/sprint12.8/test_vertex_stream.py.
FIXTURE_DIR = (
    Path(__file__).resolve().parents[2]
    / "verification"
    / "fixtures"
    / "vertex_streaming"
)


def _load_fixture(name: str) -> str:
    path = FIXTURE_DIR / name
    if not path.exists():
        pytest.skip(
            f"Vertex fixture {name} missing -- LA must run "
            f"verification/verify_vertex_streaming_schema.py first"
        )
    return path.read_text(encoding="utf-8")


def _make_test_context():
    """Minimal TurnContext for fixture-replay tests."""
    from server.engine_rebuild.model_router import ModelConfig, Provider
    from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
    from server.engine_rebuild.turn_handler import TurnContext

    model_config = ModelConfig(
        model_id="publishers/google/models/gemini-2.5-flash",
        provider=Provider.VERTEX,
        max_output_tokens=8192,
        supports_thinking=True,
        supports_vision=True,
        supports_effort=False,
        context_window=1_000_000,
    )
    return TurnContext(
        messages=(
            {"role": "user", "content": [{"type": "text", "text": "Say OK"}]},
        ),
        system_blocks=(),
        enabled_tools=(),
        model_config=model_config,
        thinking_spec=ThinkingSpec(
            mode=ThinkingMode.DISABLED, budget_tokens=None,
        ),
        effort_level=None,
        api_key="test-key-not-used-in-fixture-replay",
    )


async def _async_iter(items):
    for item in items:
        yield item


def _wire_mock_sse(mock_client, fixture_sse: str, status_code: int):
    """Make httpx.AsyncClient stream the fixture lines back as SSE."""
    mock_response = MagicMock()
    mock_response.status_code = status_code
    mock_response.aiter_lines = lambda: _async_iter(fixture_sse.splitlines())
    mock_response.aread = AsyncMock(return_value=b"")

    mock_stream = MagicMock()
    mock_stream.__aenter__ = AsyncMock(return_value=mock_response)
    mock_stream.__aexit__ = AsyncMock(return_value=None)

    mock_client.return_value.__aenter__ = AsyncMock(
        return_value=mock_client.return_value,
    )
    mock_client.return_value.__aexit__ = AsyncMock(return_value=None)
    mock_client.return_value.stream = MagicMock(return_value=mock_stream)


@pytest.mark.asyncio
async def test_text_basic_emits_text_delta():
    """text_basic fixture -> at least one TextDelta + InputTokensUsed + OutputTokensUsed."""
    from server.engine_rebuild.vertex_stream import stream_vertex

    fixture_sse = _load_fixture("text_basic.sse")
    context = _make_test_context()

    events = []
    with patch(
        "server.engine_rebuild.vertex_stream.httpx.AsyncClient",
    ) as mock_client:
        _wire_mock_sse(mock_client, fixture_sse, status_code=200)
        async for event in stream_vertex(context):
            events.append(event)

    text_deltas = [e for e in events if isinstance(e, TextDelta)]
    input_tokens = [e for e in events if isinstance(e, InputTokensUsed)]
    output_tokens = [e for e in events if isinstance(e, OutputTokensUsed)]

    assert text_deltas, "expected at least one TextDelta event"
    assert input_tokens, "expected exactly one InputTokensUsed event"
    assert output_tokens, "expected exactly one OutputTokensUsed event"
    assert len(input_tokens) == 1, (
        "UsageGate must emit InputTokensUsed exactly once per turn"
    )
    assert len(output_tokens) == 1, (
        "UsageGate must emit OutputTokensUsed exactly once per turn"
    )


@pytest.mark.asyncio
async def test_thinking_part_emits_thinking_delta():
    """text_with_thinking fixture -> ThinkingDelta + TextDelta with thinking-before-text ordering."""
    from server.engine_rebuild.vertex_stream import stream_vertex

    fixture_sse = _load_fixture("text_with_thinking.sse")
    context = _make_test_context()

    events = []
    with patch(
        "server.engine_rebuild.vertex_stream.httpx.AsyncClient",
    ) as mock_client:
        _wire_mock_sse(mock_client, fixture_sse, status_code=200)
        async for event in stream_vertex(context):
            events.append(event)

    thinking_deltas = [e for e in events if isinstance(e, ThinkingDelta)]
    text_deltas = [e for e in events if isinstance(e, TextDelta)]

    assert thinking_deltas, (
        "expected ThinkingDelta events from text_with_thinking fixture; "
        "regression candidate is part.thought=True detection in _normalize_part"
    )
    assert text_deltas, "expected at least one TextDelta in the final answer"

    # ThinkingDeltas must precede the final text answer in order.
    first_text_idx = next(
        i for i, e in enumerate(events) if isinstance(e, TextDelta)
    )
    last_thinking_idx = max(
        (i for i, e in enumerate(events) if isinstance(e, ThinkingDelta)),
        default=-1,
    )
    assert last_thinking_idx < first_text_idx, (
        "ThinkingDelta events must precede the first TextDelta in the event stream"
    )


@pytest.mark.asyncio
async def test_function_call_emits_tool_use_block():
    """text_with_tool_call fixture -> ToolUseBlock with name + input + namespaced thought signature metadata."""
    from server.engine_rebuild.vertex_stream import stream_vertex

    fixture_sse = _load_fixture("text_with_tool_call.sse")
    context = _make_test_context()

    events = []
    with patch(
        "server.engine_rebuild.vertex_stream.httpx.AsyncClient",
    ) as mock_client:
        _wire_mock_sse(mock_client, fixture_sse, status_code=200)
        async for event in stream_vertex(context):
            events.append(event)

    tool_use_blocks = [e for e in events if isinstance(e, ToolUseBlock)]
    assert tool_use_blocks, (
        "expected at least one ToolUseBlock from text_with_tool_call fixture"
    )
    block = tool_use_blocks[0]
    assert block.name == "get_weather", (
        f"expected name='get_weather', got '{block.name}'"
    )
    assert isinstance(block.input, dict), "ToolUseBlock.input must be dict"
    assert "city" in block.input, (
        "expected 'city' arg in the function call input"
    )
    assert block.tool_use_id, "ToolUseBlock.tool_use_id must be non-empty"

    # Verified via fixture: Vertex emits thoughtSignature SIBLING to functionCall
    # on the same part. Must round-trip via provider_metadata per
    # stream_events.ToolUseBlock docstring contract.
    assert block.provider_metadata is not None, (
        "expected provider_metadata to carry gemini_thought_signature; "
        "fixture shows thoughtSignature emitted on the functionCall part"
    )
    assert "gemini_thought_signature" in block.provider_metadata, (
        "provider_metadata must use the namespaced key "
        "'gemini_thought_signature' for cross-provider safety per "
        "ToolUseBlock docstring"
    )
    assert isinstance(
        block.provider_metadata["gemini_thought_signature"], str,
    )
    assert block.provider_metadata["gemini_thought_signature"], (
        "thoughtSignature must be non-empty string when present in fixture"
    )


@pytest.mark.asyncio
async def test_http_429_raises_a_plain_turn_error_not_retried_in_the_engine():
    """HTTP 429 -> a RAISED TurnError, not retriable in the engine.

    Deliberately reversed by argonglobal (plan fold A1 + round 5 answer 4):
    the bridge raises like every other bridge, so _retry_on_transient sees
    it; a 429 is not retried in the engine (waiting it out is the loop's job)
    and is shown in plain words with Google's reason code, never raw text."""
    from server.engine_rebuild.vertex_stream import stream_vertex

    context = _make_test_context()
    with patch(
        "server.engine_rebuild.vertex_stream.httpx.AsyncClient",
    ) as mock_client:
        _wire_mock_sse(mock_client, "", status_code=429)
        mock_client.return_value.stream.return_value.__aenter__.return_value.aread = AsyncMock(
            return_value=(b'{"error":{"code":429,"message":"rate limit exceeded",'
                          b'"status":"RESOURCE_EXHAUSTED"}}'),
        )
        with pytest.raises(TurnError) as caught:
            async for _event in stream_vertex(context):
                pass

    assert caught.value.retriable is False, "a 429 is not retried in the engine"
    assert caught.value.code == "http_429"
    assert "RESOURCE_EXHAUSTED" in caught.value.message
    assert "rate limit exceeded" not in caught.value.message


@pytest.mark.asyncio
async def test_http_400_raises_non_retriable_turn_error():
    """HTTP 400 (bad request) -> a raised TurnError, retriable=False (raised,
    not yielded, since argonglobal A1)."""
    from server.engine_rebuild.vertex_stream import stream_vertex

    context = _make_test_context()
    with patch(
        "server.engine_rebuild.vertex_stream.httpx.AsyncClient",
    ) as mock_client:
        _wire_mock_sse(mock_client, "", status_code=400)
        mock_client.return_value.stream.return_value.__aenter__.return_value.aread = AsyncMock(
            return_value=b'{"error":{"code":400,"message":"invalid argument"}}',
        )
        with pytest.raises(TurnError) as caught:
            async for _event in stream_vertex(context):
                pass

    assert caught.value.retriable is False, "HTTP 400 must be non-retriable"
    assert caught.value.code == "http_400"


@pytest.mark.asyncio
async def test_missing_api_key_raises_non_retriable_turn_error():
    """TurnContext with empty api_key -> a raised missing_api_key TurnError,
    non-retriable, before any event (raised since argonglobal A1)."""
    from server.engine_rebuild.vertex_stream import stream_vertex

    ctx = _make_test_context()
    ctx_no_key = ctx.__class__(**{**ctx.__dict__, "api_key": ""})

    events = []
    with pytest.raises(TurnError) as caught:
        async for event in stream_vertex(ctx_no_key):
            events.append(event)

    assert events == []
    assert caught.value.code == "missing_api_key"
    assert caught.value.retriable is False


@pytest.mark.asyncio
async def test_api_client_routes_vertex_provider():
    """api_client.stream_api_call routes Provider.VERTEX to stream_vertex (not the deferred-providers stub)."""
    from server.engine_rebuild.api_client import stream_api_call
    from server.engine_rebuild.model_router import Provider

    context = _make_test_context()
    assert context.model_config.provider == Provider.VERTEX

    fixture_sse = _load_fixture("text_basic.sse")
    events = []
    with patch(
        "server.engine_rebuild.vertex_stream.httpx.AsyncClient",
    ) as mock_client:
        _wire_mock_sse(mock_client, fixture_sse, status_code=200)
        async for event in stream_api_call(context):
            events.append(event)

    turn_errors = [e for e in events if isinstance(e, TurnError)]
    assert not any(
        getattr(e, "code", None) == "provider_not_implemented"
        for e in turn_errors
    ), (
        "api_client must route Provider.VERTEX to stream_vertex, not the "
        "deferred-providers stub"
    )
    text_deltas = [e for e in events if isinstance(e, TextDelta)]
    assert text_deltas, (
        "expected text events from the routed Vertex stream; if zero, the "
        "dispatch case in api_client.py never reached stream_vertex"
    )
