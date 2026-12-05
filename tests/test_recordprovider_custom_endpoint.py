"""recordprovider: with a base_url, the record names the provider.

Oracle: docs/PLANS/done/loop-cost-and-ops/2026-09-18-recordprovider-a-custom-endpoint-means-the-record-names-the-provider.md

When a request carries a custom endpoint, shape detection is the wrong
authority -- Azure deployment names and other private ids have no public
prefix. The parser already overrode the record-less get_model_config
view for keyless classes; a non-empty base_url is the same kind of
signal. get_model_config stays record-less. No manifest entry is
invented for a deployment name; capabilities stay the UNKNOWN floor
with only the provider field corrected.

The four polarities:

(a) provider=openai, base_url set, id azure-reviewer-1 -> Provider.OPENAI,
    reaches stream_responses at <base_url>/responses.
(b) provider=openai, no base_url, same id -> UNKNOWN, refused with the
    existing unrecognized-provider error.
(c) a keyless record still overrides exactly as before (class operand,
    even without a base_url).
(d) a public prefix id (gpt-5.1) WITH a base_url still resolves OPENAI.
"""
from __future__ import annotations

import dataclasses

import pytest

from server.engine_rebuild.agent_loop import _build_turn_context
from server.engine_rebuild.model_router import Provider, get_model_config
from server.engine_rebuild.stream_events import TurnError

_AZURE_V1 = "https://example.openai.azure.com/openai/v1"
_DEPLOYMENT = "azure-reviewer-1"
_PUBLIC_PREFIX = "gpt-5.1"
_EXISTING_UNKNOWN_ERROR = (
    f"Unrecognized provider 'unknown' for model '{_DEPLOYMENT}'"
)


def _parse(monkeypatch, **fields):
    """Drive parse_stream_request from an explicit body.

    Short-circuits roster lookup and the delegated-search resolve, same
    isolation as tests/sprint_epic_b/test_b6_a1_keyless_wire.py.
    """
    import server.routes.stream_request_parser as parser_mod

    monkeypatch.setattr(parser_mod, "_resolve_agent_config", lambda data: None)
    monkeypatch.setattr(parser_mod, "model_supports_tool_calling", lambda m, *_a: False)
    body = {"message": "hi"}
    body.update(fields)
    return parser_mod.parse_stream_request(body)


def _turn_from_parse(config, api_key):
    bound = dataclasses.replace(config, api_key=api_key)
    return _build_turn_context(bound, system_blocks=())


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
async def test_custom_endpoint_unknown_id_uses_record_provider(monkeypatch):
    """(a) provider=openai, base_url set, deployment-shaped id resolves
    OPENAI and reaches stream_responses at <base_url>/responses.

    Capabilities stay the record-less UNKNOWN floor with only provider
    corrected -- no manifest entry is invented for the deployment name.
    """
    from server.engine_rebuild.openai_stream import stream_openai
    from server.engine_rebuild.responses_stream import stream_responses

    shape = get_model_config(_DEPLOYMENT)
    assert shape.provider is Provider.UNKNOWN
    assert shape.supports_web_search is False
    assert shape.supports_thinking is False
    assert shape.max_output_tokens == 4096

    client = _patch_both_http(monkeypatch)
    config, api_key, err = _parse(
        monkeypatch,
        provider="openai",
        model=_DEPLOYMENT,
        api_key="sk-test",
        base_url=_AZURE_V1,
    )
    assert err is None
    assert config.model_config.provider is Provider.OPENAI
    assert config.model_config == dataclasses.replace(
        shape, provider=Provider.OPENAI,
    )
    assert config.base_url == _AZURE_V1

    ctx = _turn_from_parse(config, api_key)
    routed = await _routed_fn(monkeypatch, ctx)

    assert routed is stream_responses
    assert routed is not stream_openai
    assert client.calls, "expected an HTTP POST"
    assert client.calls[0]["method"] == "POST"
    assert client.calls[0]["url"] == f"{_AZURE_V1}/responses"


@pytest.mark.asyncio
async def test_unknown_id_without_base_url_still_refused(monkeypatch):
    """(b) provider=openai, no base_url, same deployment id stays UNKNOWN
    and is refused with the existing unrecognized-provider error.

    Negative for the base_url operand: removing it from the override
    (always-override) would make this pass the parser as OPENAI.
    """
    shape = get_model_config(_DEPLOYMENT)
    assert shape.provider is Provider.UNKNOWN

    config, api_key, err = _parse(
        monkeypatch,
        provider="openai",
        model=_DEPLOYMENT,
        api_key="sk-test",
    )
    assert err is None
    assert config.model_config.provider is Provider.UNKNOWN
    assert config.model_config == shape
    assert config.base_url == ""

    ctx = _turn_from_parse(config, api_key)
    events = await _drain(ctx)
    errors = [e for e in events if isinstance(e, TurnError)]
    assert errors, "expected the existing unknown-provider refusal"
    assert errors[0].code == "unknown_provider"
    assert errors[0].message == _EXISTING_UNKNOWN_ERROR


def test_keyless_record_still_overrides_without_base_url(monkeypatch):
    """(c) A keyless record still overrides by class, exactly as before.

    Negative for the KEYLESS_PROVIDERS operand: a local id shape-detects
    UNKNOWN, and this case has no base_url, so only the keyless class
    fires the override.
    """
    shape = get_model_config("llama3.2:1b")
    assert shape.provider is Provider.UNKNOWN

    config, api_key, err = _parse(
        monkeypatch,
        provider="ollama",
        model="llama3.2:1b",
        api_key="",
        base_url="",
    )
    assert err is None
    assert config.model_config.provider is Provider.OLLAMA
    assert config.model_config.model_id == "llama3.2:1b"
    assert config.model_config == dataclasses.replace(
        shape, provider=Provider.OLLAMA,
    )
    assert config.base_url == ""


def test_public_prefix_id_with_base_url_still_openai(monkeypatch):
    """(d) A public prefix id (gpt-5.1) WITH a base_url still resolves
    OPENAI -- the override agrees with the shape, no regression.
    """
    shape = get_model_config(_PUBLIC_PREFIX)
    assert shape.provider is Provider.OPENAI

    config, api_key, err = _parse(
        monkeypatch,
        provider="openai",
        model=_PUBLIC_PREFIX,
        api_key="sk-test",
        base_url=_AZURE_V1,
    )
    assert err is None
    assert config.model_config.provider is Provider.OPENAI
    assert config.model_config == dataclasses.replace(
        shape, provider=Provider.OPENAI,
    )
    assert config.base_url == _AZURE_V1
