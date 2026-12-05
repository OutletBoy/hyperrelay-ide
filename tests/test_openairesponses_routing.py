"""openairesponses: Provider.OPENAI runs every model on the Responses API.

Oracle: docs/PLANS/done/loop-cost-and-ops/2026-09-18-openairesponses-the-openai-provider-runs-every-model-on-the-responses-api.md

Official current docs (audit-chain step 2, fetched 2026-09-18):
https://developers.openai.com/api/reference/resources/responses/methods/create/
POST /responses. An Azure OpenAI v1 base
(https://<resource>.openai.azure.com/openai/v1) is the same public surface
with a Bearer header; this slice adds no Azure-specific code and no
api-version.

The four polarities:

(a) OpenAI turn, non-search deployment-shaped id -> stream_responses,
    POST <base_url>/responses.
(b) OpenAI turn, search-capable id -> still stream_responses, still offers
    native web_search.
(c) openai_compat turn -> still POST <base_url>/chat/completions.
(d) Provider.OPENAI base_url override lands in the Responses endpoint
    verbatim.
"""
from __future__ import annotations

import pytest

from server.engine_rebuild.model_router import ModelConfig, Provider
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.turn_handler import TurnContext

_AZURE_V1 = "https://example.openai.azure.com/openai/v1"


def _ctx(*, model_id: str, provider: str, base_url: str = _AZURE_V1,
         api_key: str = "sk-test"):
    mc = ModelConfig(
        model_id=model_id,
        provider=Provider(provider),
        max_output_tokens=4096,
        supports_thinking=False,
        supports_vision=False,
        supports_effort=False,
        context_window=32_000,
    )
    return TurnContext(
        messages=({"role": "user", "content": "hi"},),
        system_blocks=(),
        enabled_tools=(),
        model_config=mc,
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=None),
        effort_level=None,
        api_key=api_key,
        base_url=base_url,
    )


class _EmptyResponse:
    status_code = 200

    async def aread(self):
        return b""

    async def aiter_lines(self):
        if False:
            yield ""


class _StreamCM:
    def __init__(self, response):
        self._response = response

    async def __aenter__(self):
        return self._response

    async def __aexit__(self, *a):
        return False


class _CaptureHTTPClient:
    calls: list = []

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def stream(self, method, url, json=None, headers=None):
        type(self).calls.append({
            "method": method,
            "url": url,
            "json": dict(json or {}),
            "headers": dict(headers or {}),
        })
        return _StreamCM(_EmptyResponse())


def _patch_both_http(monkeypatch):
    import server.engine_rebuild.openai_stream as openai_stream
    import server.engine_rebuild.responses_stream as responses_stream

    _CaptureHTTPClient.calls = []
    monkeypatch.setattr(openai_stream.httpx, "AsyncClient", _CaptureHTTPClient)
    monkeypatch.setattr(responses_stream.httpx, "AsyncClient", _CaptureHTTPClient)
    return _CaptureHTTPClient


async def _drain(context):
    from server.engine_rebuild import api_client

    return [e async for e in api_client.stream_api_call(context)]


async def _routed_fn(monkeypatch, context):
    from server.engine_rebuild import api_client

    seen: dict = {}
    orig = api_client._retry_on_transient

    async def _spy(fn, ctx, *args, **kwargs):
        seen["fn"] = fn
        async for event in orig(fn, ctx, *args, **kwargs):
            yield event

    monkeypatch.setattr(api_client, "_retry_on_transient", _spy)
    await _drain(context)
    return seen.get("fn")


@pytest.mark.asyncio
async def test_openai_non_search_deployment_routes_to_responses_endpoint(
        monkeypatch):
    """(a) A Provider.OPENAI turn with a deployment-shaped, non-search id
    routes to stream_responses and POSTs to <base_url>/responses."""
    from server.engine_rebuild.openai_stream import stream_openai
    from server.engine_rebuild.responses_stream import stream_responses

    client = _patch_both_http(monkeypatch)
    ctx = _ctx(model_id="azure-reviewer-1", provider="openai")
    routed = await _routed_fn(monkeypatch, ctx)

    assert routed is stream_responses, (
        "non-search OpenAI ids must use the Responses bridge, not chat completions")
    assert routed is not stream_openai
    assert client.calls, "expected an HTTP POST"
    assert client.calls[0]["method"] == "POST"
    assert client.calls[0]["url"] == f"{_AZURE_V1}/responses"


@pytest.mark.asyncio
async def test_openai_search_capable_still_routes_and_offers_search(
        monkeypatch):
    """(b) A search-capable OpenAI id still routes to stream_responses and
    still offers native web_search. model_web_search_capable remains the
    OFFERING gate, not the route."""
    from server.engine_rebuild.responses_stream import stream_responses

    import dataclasses
    from server.engine_rebuild import mode_state

    client = _patch_both_http(monkeypatch)
    # webfinish H5: native in-stream search is sent where a search runs unasked.
    mode_state.set_mode("routing-native-search", "bypass")
    ctx = dataclasses.replace(_ctx(model_id="gpt-5.1", provider="openai"),
                              session_id="routing-native-search")
    routed = await _routed_fn(monkeypatch, ctx)

    assert routed is stream_responses
    assert client.calls, "expected an HTTP POST"
    assert client.calls[0]["url"] == f"{_AZURE_V1}/responses"
    tools = client.calls[0]["json"].get("tools") or []
    assert {"type": "web_search"} in tools, (
        "search-capable OpenAI ids must still be offered native web_search")


_AZURE_V1_OVERRIDE = "https://hr-openairesponses.openai.azure.com/openai/v1"


@pytest.mark.asyncio
async def test_openai_base_url_override_lands_verbatim_on_responses(
        monkeypatch):
    """(d) A Provider.OPENAI base_url override is the Responses endpoint
    prefix verbatim: POST <base_url>/responses, no api-version, Bearer auth.
    """
    client = _patch_both_http(monkeypatch)
    ctx = _ctx(
        model_id="azure-reviewer-1",
        provider="openai",
        base_url=_AZURE_V1_OVERRIDE,
    )
    await _drain(ctx)

    assert client.calls, "expected an HTTP POST"
    posted = client.calls[0]
    assert posted["url"] == f"{_AZURE_V1_OVERRIDE}/responses"
    assert "api-version" not in posted["url"]
    assert posted["headers"].get("Authorization") == "Bearer sk-test"


@pytest.mark.asyncio
async def test_openai_compat_still_posts_to_chat_completions(monkeypatch):
    """(c) An openai_compat turn is untouched: it still POSTs to
    <base_url>/chat/completions, never /responses."""
    from server.engine_rebuild.openai_stream import stream_openai
    from server.engine_rebuild.responses_stream import stream_responses

    client = _patch_both_http(monkeypatch)
    ctx = _ctx(model_id="azure-reviewer-1", provider="openai_compat")
    routed = await _routed_fn(monkeypatch, ctx)

    assert routed is stream_openai, (
        "openai_compat must stay on the chat-completions bridge")
    assert routed is not stream_responses
    assert client.calls, "expected an HTTP POST"
    assert client.calls[0]["method"] == "POST"
    assert client.calls[0]["url"] == f"{_AZURE_V1}/chat/completions"
