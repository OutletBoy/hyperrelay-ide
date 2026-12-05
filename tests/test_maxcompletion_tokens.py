"""maxcompletion: the Chat Completions bridge sends the field the model accepts.

Oracle: plan docs/PLANS/done/loop-cost-and-ops/2026-09-18-maxcompletion-the-openai-compatible-bridge-sends-the-field-the-model-accepts.md
and the live AZURE-1 400 (msg-002852). The reasoning flag is not the selector
for the token-cap field; openai and openai_compat default to
max_completion_tokens even when the model id has no manifest entry.
"""
from __future__ import annotations

import pytest

from server.engine_rebuild.model_router import ModelConfig, Provider
from server.engine_rebuild.openai_stream import _build_payload, stream_openai
from server.engine_rebuild.stream_events import TurnError
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.turn_handler import TurnContext

_AZURE_BASE = "https://example.openai.azure.com/openai/v1"
_LEGACY_BASE = "http://127.0.0.1:39281/v1"
_OTHER_LEGACY_BASE = "http://127.0.0.1:39282/v1"

_CAP_UNSUPPORTED = (
    b'{"error":{"message":"Unsupported parameter: '
    b"'max_completion_tokens' is not supported with this model. "
    b"Use 'max_tokens' instead.\"}}"
)
_OTHER_400 = (
    b'{"error":{"message":"Invalid API key provided."}}'
)


@pytest.fixture(autouse=True)
def _reset_legacy_token_cap_memory():
    """Each test starts with an empty process-lifetime cache."""
    import server.engine_rebuild.openai_stream as openai_stream
    cache = getattr(openai_stream, "_LEGACY_MAX_TOKENS_BASES", None)
    if cache is not None:
        cache.clear()
    yield
    cache = getattr(openai_stream, "_LEGACY_MAX_TOKENS_BASES", None)
    if cache is not None:
        cache.clear()


def _ctx(*, model_id: str, provider: str, max_out: int = 4096,
         base_url: str = _AZURE_BASE, api_key: str = "sk-test"):
    mc = ModelConfig(
        model_id=model_id,
        provider=Provider(provider),
        max_output_tokens=max_out,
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


def test_openai_compat_request_carries_max_completion_tokens_not_max_tokens():
    """(a) A request built for openai_compat carries max_completion_tokens
    and not max_tokens -- including a manifest-absent Azure deployment name."""
    body = _build_payload(_ctx(model_id="azure-reviewer-1", provider="openai_compat"))
    assert "max_completion_tokens" in body, (
        "openai_compat must send max_completion_tokens by default")
    assert "max_tokens" not in body, (
        "openai_compat must not send the deprecated max_tokens field")
    assert body["max_completion_tokens"] == 4096


def test_openai_request_carries_max_completion_tokens_not_max_tokens():
    """Decision 1 operand: the openai provider (a non-reasoning id) also
    defaults to max_completion_tokens. Removing only 'openai' from the
    provider set must fail this test."""
    body = _build_payload(_ctx(model_id="gpt-4o", provider="openai"))
    assert "max_completion_tokens" in body, (
        "openai must send max_completion_tokens by default")
    assert "max_tokens" not in body, (
        "openai must not send the deprecated max_tokens field")
    assert body["max_completion_tokens"] == 4096


class _ScriptedResponse:
    def __init__(self, status_code, body=b"", lines=()):
        self.status_code = status_code
        self._body = body
        self._lines = lines

    async def aread(self):
        return self._body

    async def aiter_lines(self):
        for line in self._lines:
            yield line


class _ScriptedStreamCM:
    def __init__(self, response):
        self._response = response

    async def __aenter__(self):
        return self._response

    async def __aexit__(self, *a):
        return False


class _ScriptedHTTPClient:
    calls: list = []
    script: list = []

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def stream(self, method, url, json=None, headers=None):
        idx = len(type(self).calls)
        type(self).calls.append({
            "method": method,
            "url": url,
            "json": dict(json or {}),
        })
        spec = type(self).script[idx]
        return _ScriptedStreamCM(_ScriptedResponse(
            spec["status"], spec.get("body", b""), spec.get("lines", ()),
        ))


def _patch_http(monkeypatch, script):
    import server.engine_rebuild.openai_stream as openai_stream
    _ScriptedHTTPClient.calls = []
    _ScriptedHTTPClient.script = list(script)
    monkeypatch.setattr(openai_stream.httpx, "AsyncClient", _ScriptedHTTPClient)
    return _ScriptedHTTPClient


@pytest.mark.asyncio
async def test_compat_400_naming_max_completion_tokens_resends_once_with_max_tokens(
        monkeypatch):
    """(b) A mocked 400 naming max_completion_tokens as unsupported triggers
    exactly one resend carrying max_tokens."""
    client = _patch_http(monkeypatch, (
        {"status": 400, "body": _CAP_UNSUPPORTED},
        {"status": 200, "lines": ()},
    ))
    ctx = _ctx(model_id="llama-local", provider="openai_compat",
               base_url=_LEGACY_BASE)
    events = [e async for e in stream_openai(ctx)]
    assert events == []
    assert len(client.calls) == 2, (
        "unsupported max_completion_tokens must resend exactly once")
    first, second = client.calls[0]["json"], client.calls[1]["json"]
    assert "max_completion_tokens" in first and "max_tokens" not in first
    assert "max_tokens" in second and "max_completion_tokens" not in second
    assert second["max_tokens"] == first["max_completion_tokens"]


@pytest.mark.asyncio
async def test_compat_remembers_legacy_cap_and_sends_max_tokens_first(
        monkeypatch):
    """(b) A second request to the SAME base URL sends max_tokens FIRST --
    the remembered answer, no second failed attempt."""
    client = _patch_http(monkeypatch, (
        {"status": 400, "body": _CAP_UNSUPPORTED},
        {"status": 200, "lines": ()},
        {"status": 200, "lines": ()},
    ))
    ctx = _ctx(model_id="llama-local", provider="openai_compat",
               base_url=_LEGACY_BASE)
    async for _ in stream_openai(ctx):
        pass
    async for _ in stream_openai(ctx):
        pass
    assert len(client.calls) == 3, (
        "second turn must not repeat the failed max_completion_tokens probe")
    third = client.calls[2]["json"]
    assert "max_tokens" in third and "max_completion_tokens" not in third


@pytest.mark.asyncio
async def test_legacy_cap_memory_is_keyed_by_base_url(monkeypatch):
    """A remembered answer for one base URL must not leak to another.
    Removing the per-URL key (a process-wide flag) fails this test."""
    client = _patch_http(monkeypatch, (
        {"status": 400, "body": _CAP_UNSUPPORTED},
        {"status": 200, "lines": ()},
        {"status": 200, "lines": ()},
    ))
    first_ctx = _ctx(model_id="llama-local", provider="openai_compat",
                     base_url=_LEGACY_BASE)
    other_ctx = _ctx(model_id="llama-local", provider="openai_compat",
                     base_url=_OTHER_LEGACY_BASE)
    async for _ in stream_openai(first_ctx):
        pass
    async for _ in stream_openai(other_ctx):
        pass
    assert len(client.calls) == 3
    other_first = client.calls[2]["json"]
    assert "max_completion_tokens" in other_first
    assert "max_tokens" not in other_first


@pytest.mark.asyncio
async def test_compat_400_about_anything_else_is_raised_without_resend(
        monkeypatch):
    """(c) A mocked 400 that does not name max_completion_tokens is raised
    unchanged, no resend attempted."""
    client = _patch_http(monkeypatch, (
        {"status": 400, "body": _OTHER_400},
        {"status": 200, "lines": ()},
    ))
    ctx = _ctx(model_id="llama-local", provider="openai_compat",
               base_url=_LEGACY_BASE)
    with pytest.raises(TurnError) as caught:
        async for _ in stream_openai(ctx):
            pass
    assert caught.value.code == "bad_request"
    assert "Invalid API key" in caught.value.message
    assert len(client.calls) == 1, "any other 400 must not resend"


@pytest.mark.asyncio
async def test_openai_400_naming_max_completion_tokens_does_not_resend(
        monkeypatch):
    """Retry is openai_compat-only. Removing that provider operand must fail."""
    client = _patch_http(monkeypatch, (
        {"status": 400, "body": _CAP_UNSUPPORTED},
        {"status": 200, "lines": ()},
    ))
    ctx = _ctx(model_id="gpt-4o", provider="openai", base_url="")
    with pytest.raises(TurnError):
        async for _ in stream_openai(ctx):
            pass
    assert len(client.calls) == 1, "openai must not retry toward max_tokens"


@pytest.mark.asyncio
async def test_compat_never_retries_max_tokens_toward_max_completion_tokens(
        monkeypatch):
    """Never the other direction: a 400 naming max_tokens as unsupported
    is raised, no resend with max_completion_tokens."""
    body = (
        b'{"error":{"message":"Unsupported parameter: '
        b"'max_tokens' is not supported with this model. "
        b"Use 'max_completion_tokens' instead.\"}}"
    )
    client = _patch_http(monkeypatch, (
        {"status": 400, "body": body},
        {"status": 200, "lines": ()},
    ))
    ctx = _ctx(model_id="azure-reviewer-1", provider="openai_compat",
               base_url=_AZURE_BASE)
    with pytest.raises(TurnError):
        async for _ in stream_openai(ctx):
            pass
    assert len(client.calls) == 1
    sent = client.calls[0]["json"]
    assert "max_completion_tokens" in sent
    assert "max_tokens" not in sent
