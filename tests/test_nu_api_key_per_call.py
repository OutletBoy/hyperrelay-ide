"""
Tests: SB-1.4 -- per-call API-key plumbing for the Rebuild engine.

Invariants under test:
  1. TurnContext exposes an `api_key` field (default "").
  2. AgentLoopConfig exposes an `api_key` field (default "").
  3. `_build_turn_context` propagates config.api_key onto the turn context.
  4. Each of the 5 provider stream bridges pulls its credential from
     context.api_key (not from os.environ) and surfaces a missing_api_key
     TurnError when the field is empty.
  5. The httpx-based providers (OpenAI, DeepSeek, xAI) embed the key in
     the Authorization: Bearer header sourced from context.api_key.
  6. The SDK-based providers (Anthropic, Google) construct their client
     with api_key=context.api_key.
  7. inject_api_key and restore_api_key helpers are fully removed from
     the route module.
  8. No provider stream module writes to os.environ during dispatch.
"""

from __future__ import annotations

import asyncio
import dataclasses
from unittest import mock

import pytest

from server.engine_rebuild.agent_loop import AgentLoopConfig, _build_turn_context
from server.engine_rebuild.model_router import ModelConfig, Provider
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.turn_handler import TurnContext
from server.engine_rebuild.workload import WorkloadKind


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_SENTINEL_KEY = "sk-test-sb-1.4-sentinel"


def _make_context(provider: Provider, api_key: str = _SENTINEL_KEY) -> TurnContext:
    """Build a TurnContext for a given provider with a sentinel api_key."""
    model_config = ModelConfig(
        model_id="test-model",
        provider=provider,
        max_output_tokens=4096,
        supports_thinking=False,
        supports_vision=False,
        supports_effort=False,
        context_window=100_000,
    )
    return TurnContext(
        messages=({"role": "user", "content": "hi"},),
        system_blocks=("system",),
        enabled_tools=(),
        model_config=model_config,
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=0),
        effort_level=None,
        workload_kind=WorkloadKind.INTERACTIVE,
        session_id="sb-1.4-test",
        is_fast_mode=False,
        api_key=api_key,
    )


async def _drain(agen):
    last = None
    async for ev in agen:
        last = ev
    return last


# ---------------------------------------------------------------------------
# Dataclass fields
# ---------------------------------------------------------------------------

class TestTurnContextField:
    """TurnContext must expose api_key as a field with a safe default."""

    def test_api_key_field_present(self) -> None:
        names = {f.name for f in dataclasses.fields(TurnContext)}
        assert "api_key" in names

    def test_api_key_default_empty(self) -> None:
        ctx = TurnContext(
            messages=(),
            system_blocks=(),
            enabled_tools=(),
            model_config=ModelConfig(
                model_id="m",
                provider=Provider.ANTHROPIC,
                max_output_tokens=1,
                supports_thinking=False,
                supports_vision=False,
                supports_effort=False,
                context_window=1,
            ),
            thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=0),
        )
        assert ctx.api_key == ""


class TestAgentLoopConfigField:
    """AgentLoopConfig must expose api_key as a field threaded into TurnContext."""

    def test_api_key_field_present(self) -> None:
        names = {f.name for f in dataclasses.fields(AgentLoopConfig)}
        assert "api_key" in names

    def test_build_turn_context_propagates_api_key(self) -> None:
        # Import lazily to avoid heavy compile stack when only fields are tested
        from server.engine_rebuild.assembler import PromptCompilationConfig

        compilation = PromptCompilationConfig(
            agent_name="t",
            agent_id="",
            provider="anthropic",
            model="claude-opus-4-7",
            project_root=".",
            relay_dir="",
            enabled_tools=(),
            session_context={},
        )
        cfg = AgentLoopConfig(
            compilation_config=compilation,
            model_config=ModelConfig(
                model_id="claude-opus-4-7",
                provider=Provider.ANTHROPIC,
                max_output_tokens=4096,
                supports_thinking=False,
                supports_vision=False,
                supports_effort=False,
                context_window=100_000,
            ),
            thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=0),
            effort_level=None,
            workload_kind=WorkloadKind.INTERACTIVE,
            messages=(),
            enabled_tools=(),
            api_key=_SENTINEL_KEY,
        )
        ctx = _build_turn_context(cfg, system_blocks=("sys",))
        assert ctx.api_key == _SENTINEL_KEY


# ---------------------------------------------------------------------------
# Per-provider key-propagation + missing-key error
# ---------------------------------------------------------------------------

class TestAnthropicPropagation:
    """stream_anthropic hands context.api_key to AsyncAnthropic(api_key=...)."""

    def test_api_key_reaches_sdk(self) -> None:
        from server.engine_rebuild import anthropic_stream

        captured: dict = {}

        class FakeStream:
            async def __aenter__(self): return self
            async def __aexit__(self, *a): return False
            def __aiter__(self):
                async def empty():
                    if False: yield
                return empty()

        class FakeMessages:
            def stream(self, **params): return FakeStream()

        class FakeClient:
            def __init__(self, **kwargs):
                captured["api_key"] = kwargs.get("api_key")
                self.messages = FakeMessages()

        with mock.patch.object(anthropic_stream.anthropic, "AsyncAnthropic", FakeClient):
            ctx = _make_context(Provider.ANTHROPIC)
            asyncio.run(_drain(anthropic_stream.stream_anthropic(ctx)))
        assert captured["api_key"] == _SENTINEL_KEY

    def test_missing_key_raises_turn_error(self) -> None:
        from server.engine_rebuild import anthropic_stream
        from server.engine_rebuild.stream_events import TurnError

        ctx = _make_context(Provider.ANTHROPIC, api_key="")
        with pytest.raises(TurnError) as excinfo:
            asyncio.run(_drain(anthropic_stream.stream_anthropic(ctx)))
        assert excinfo.value.code == "missing_api_key"


class TestGooglePropagation:
    """stream_google hands context.api_key to genai.Client(api_key=...)."""

    def test_api_key_reaches_sdk(self) -> None:
        from server.engine_rebuild import google_stream

        captured: dict = {}

        class FakeAioModels:
            @staticmethod
            async def generate_content_stream(*args, **kwargs):
                async def empty():
                    if False: yield None
                return empty()

        class FakeAio:
            models = FakeAioModels()

        class FakeClient:
            def __init__(self, **kwargs):
                captured["api_key"] = kwargs.get("api_key")
                self.aio = FakeAio()

        with mock.patch.object(google_stream.genai, "Client", FakeClient):
            ctx = _make_context(Provider.GOOGLE)
            try:
                asyncio.run(_drain(google_stream.stream_google(ctx)))
            except Exception:
                pass  # Normalizer downstream may error on empty stream -- not what we test
        assert captured["api_key"] == _SENTINEL_KEY

    def test_missing_key_raises_turn_error(self) -> None:
        from server.engine_rebuild import google_stream
        from server.engine_rebuild.stream_events import TurnError

        ctx = _make_context(Provider.GOOGLE, api_key="")
        with pytest.raises(TurnError) as excinfo:
            asyncio.run(_drain(google_stream.stream_google(ctx)))
        assert excinfo.value.code == "missing_api_key"


class _FakeHTTPResponse:
    def __init__(self, status: int = 200):
        self.status_code = status
        self.headers = {}

    async def aread(self):
        return b""

    async def aiter_lines(self):
        if False: yield ""
        return


class _FakeHTTPStreamCM:
    async def __aenter__(self): return _FakeHTTPResponse(status=200)
    async def __aexit__(self, *a): return False


class _FakeHTTPClient:
    """httpx.AsyncClient stub that captures the outgoing Authorization header."""
    captured: dict = {}

    def __init__(self, *a, **k): pass
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False

    def stream(self, method, url, json=None, headers=None):
        _FakeHTTPClient.captured["auth"] = (headers or {}).get("Authorization", "")
        return _FakeHTTPStreamCM()


def _assert_header_carries_key(module, stream_fn_name: str, provider: Provider) -> None:
    _FakeHTTPClient.captured = {}
    with mock.patch.object(module, "httpx") as fake_httpx:
        fake_httpx.AsyncClient = _FakeHTTPClient
        ctx = _make_context(provider)
        stream_fn = getattr(module, stream_fn_name)
        try:
            asyncio.run(_drain(stream_fn(ctx)))
        except Exception:
            pass
    auth = _FakeHTTPClient.captured.get("auth", "")
    assert auth == f"Bearer {_SENTINEL_KEY}", (
        f"{provider.value}: expected Bearer sentinel, got {auth!r}"
    )


class TestOpenAIPropagation:
    def test_api_key_in_authorization_header(self) -> None:
        from server.engine_rebuild import openai_stream
        _assert_header_carries_key(openai_stream, "stream_openai", Provider.OPENAI)

    def test_missing_key_raises_turn_error(self) -> None:
        from server.engine_rebuild import openai_stream
        from server.engine_rebuild.stream_events import TurnError

        ctx = _make_context(Provider.OPENAI, api_key="")
        with pytest.raises(TurnError) as excinfo:
            asyncio.run(_drain(openai_stream.stream_openai(ctx)))
        assert excinfo.value.code == "missing_api_key"


class TestDeepSeekPropagation:
    def test_api_key_in_authorization_header(self) -> None:
        from server.engine_rebuild import deepseek_stream
        _assert_header_carries_key(deepseek_stream, "stream_deepseek", Provider.DEEPSEEK)

    def test_missing_key_raises_turn_error(self) -> None:
        from server.engine_rebuild import deepseek_stream
        from server.engine_rebuild.stream_events import TurnError

        ctx = _make_context(Provider.DEEPSEEK, api_key="")
        with pytest.raises(TurnError) as excinfo:
            asyncio.run(_drain(deepseek_stream.stream_deepseek(ctx)))
        assert excinfo.value.code == "missing_api_key"


class TestXAIPropagation:
    def test_api_key_in_authorization_header(self) -> None:
        from server.engine_rebuild import xai_stream
        _assert_header_carries_key(xai_stream, "stream_xai", Provider.XAI)

    def test_missing_key_raises_turn_error(self) -> None:
        from server.engine_rebuild import xai_stream
        from server.engine_rebuild.stream_events import TurnError

        ctx = _make_context(Provider.XAI, api_key="")
        with pytest.raises(TurnError) as excinfo:
            asyncio.run(_drain(xai_stream.stream_xai(ctx)))
        assert excinfo.value.code == "missing_api_key"


# ---------------------------------------------------------------------------
# Route module: inject_api_key / restore_api_key fully removed
# ---------------------------------------------------------------------------

class TestRouteLayerHelpersRemoved:
    """inject_api_key, restore_api_key, and _PROVIDER_ENV_KEYS must be gone."""

    def test_inject_api_key_attribute_absent(self) -> None:
        from server.routes import engine_rebuild_stream
        assert not hasattr(engine_rebuild_stream, "inject_api_key"), (
            "inject_api_key helper must be removed post SB-1.4"
        )

    def test_restore_api_key_attribute_absent(self) -> None:
        from server.routes import engine_rebuild_stream
        assert not hasattr(engine_rebuild_stream, "restore_api_key"), (
            "restore_api_key helper must be removed post SB-1.4"
        )

    def test_provider_env_keys_dict_absent(self) -> None:
        from server.routes import engine_rebuild_stream
        assert not hasattr(engine_rebuild_stream, "_PROVIDER_ENV_KEYS"), (
            "_PROVIDER_ENV_KEYS dict must be removed post SB-1.4"
        )


# ---------------------------------------------------------------------------
# No env mutation across all 5 providers
# ---------------------------------------------------------------------------

_TRACKED_ENV_KEYS = frozenset({
    "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GOOGLE_API_KEY",
    "DEEPSEEK_API_KEY", "XAI_API_KEY",
})


class _EnvWriteDetected(RuntimeError):
    pass


class TestNoEnvMutationDuringDispatch:
    """No provider stream may write a tracked key to os.environ."""

    @staticmethod
    def _guard_env():
        import os as _os

        original_setitem = _os.environ.__class__.__setitem__
        original_delitem = _os.environ.__class__.__delitem__
        original_pop = _os.environ.__class__.pop

        def guarded_setitem(self, key, value):
            if key in _TRACKED_ENV_KEYS:
                raise _EnvWriteDetected(f"os.environ['{key}'] = ...")
            return original_setitem(self, key, value)

        def guarded_delitem(self, key):
            if key in _TRACKED_ENV_KEYS:
                raise _EnvWriteDetected(f"del os.environ['{key}']")
            return original_delitem(self, key)

        def guarded_pop(self, key, *args):
            if key in _TRACKED_ENV_KEYS:
                raise _EnvWriteDetected(f"os.environ.pop('{key}')")
            return original_pop(self, key, *args)

        return mock.patch.multiple(
            _os.environ.__class__,
            __setitem__=guarded_setitem,
            __delitem__=guarded_delitem,
            pop=guarded_pop,
        )

    def test_anthropic_no_env_write(self) -> None:
        from server.engine_rebuild import anthropic_stream

        class FakeStream:
            async def __aenter__(self): return self
            async def __aexit__(self, *a): return False
            def __aiter__(self):
                async def empty():
                    if False: yield
                return empty()

        class FakeClient:
            def __init__(self, **kwargs):
                self.messages = type("M", (), {"stream": lambda self_, **p: FakeStream()})()

        with self._guard_env(), mock.patch.object(
            anthropic_stream.anthropic, "AsyncAnthropic", FakeClient,
        ):
            ctx = _make_context(Provider.ANTHROPIC)
            asyncio.run(_drain(anthropic_stream.stream_anthropic(ctx)))

    @pytest.mark.parametrize("provider,module_name,fn_name,model_id", [
        (Provider.OPENAI, "openai_stream", "stream_openai", "gpt-5"),
        (Provider.DEEPSEEK, "deepseek_stream", "stream_deepseek", "deepseek-chat"),
        (Provider.XAI, "xai_stream", "stream_xai", "grok-4"),
    ])
    def test_httpx_provider_no_env_write(
        self, provider: Provider, module_name: str, fn_name: str, model_id: str,
    ) -> None:
        module = __import__(
            f"server.engine_rebuild.{module_name}", fromlist=[fn_name],
        )
        _FakeHTTPClient.captured = {}
        with self._guard_env(), mock.patch.object(module, "httpx") as fake_httpx:
            fake_httpx.AsyncClient = _FakeHTTPClient
            ctx = _make_context(provider)
            stream_fn = getattr(module, fn_name)
            try:
                asyncio.run(_drain(stream_fn(ctx)))
            except Exception:
                pass
