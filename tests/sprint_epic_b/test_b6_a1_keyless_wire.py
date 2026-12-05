"""Epic B Slice B6-a1 -- THE KEYLESS WIRE.

Oracle (ADR-022): the B6 design spec
(docs/superpowers/specs/2026-07-13-epic-b6-local-llm-design.md) Sec 5 (keyless
wire), Sec 7 (capability posture), Sec 8 (offline UX) + the plan Tasks 1-3 --
NEVER the code under test. Zero live network: every stream drive mocks httpx or
exercises a pure helper.

The one keyless truth: three local provider classes (ollama / lmstudio /
openai_compat) become keyless citizens of every gate, route by RECORD provider
(never model-shape) onto the OpenAI-compat stream with their base_url, and a
downed runtime gets an honest, runtime-named error.
"""
from __future__ import annotations

import asyncio
import json

import pytest


# The three local provider classes -- the spec Sec 5 "one keyless truth".
_LOCAL_CLASSES = ("ollama", "lmstudio", "openai_compat")


# ===========================================================================
# TASK 1 -- arm the keyless truth (KEYLESS_PROVIDERS + every gate)
# ===========================================================================


def test_keyless_providers_carries_the_three_local_classes():
    """Spec Sec 5: KEYLESS_PROVIDERS is EXACTLY the three local classes -- no
    more (a stray member would keyless a cloud class; a §14 defect), no less."""
    from server.routes.stream_request_parser import KEYLESS_PROVIDERS
    assert KEYLESS_PROVIDERS == frozenset(_LOCAL_CLASSES)


def _fresh_manager(tmp_path):
    """A real AgentManager over an empty tmp relay dir (test_b2 pattern)."""
    from server.agent_manager import AgentManager
    relay = tmp_path / "relay"
    relay.mkdir()
    (relay / "roster.json").write_text(json.dumps({"agents": []}), encoding="utf-8")
    return AgentManager(str(relay))


def test_roster_save_accepts_empty_key_for_local_classes(tmp_path):
    """Spec Sec 5 (roster gate = one of "every gate"): each local class saves with
    an EMPTY key; a cloud (openai) record with no key keeps the hard missing-field
    rejection VERBATIM -- the same provider-class conditional both ways."""
    mgr = _fresh_manager(tmp_path)
    for provider in _LOCAL_CLASSES:
        ok, msg = mgr.add_agent({
            "id": f"local-{provider}", "name": f"Local {provider}",
            "provider": provider, "model": "llama3.2:1b", "api_key": "",
            "base_url": "http://localhost:11434/v1",
        })
        assert ok, f"{provider} keyless save must succeed, got: {msg}"

    ok, msg = mgr.add_agent({
        "id": "cloud-1", "name": "Cloudy", "provider": "openai",
        "model": "gpt-5", "api_key": "",
    })
    assert not ok, "cloud provider with no key must be rejected"
    assert "api_key" in msg


def _drive_parser_for_record(monkeypatch, provider, api_key=""):
    """Drive parse_stream_request for a resolved record. Short-circuits the
    delegated-web-search resolve -- it touches the un-bootstrapped ``state``
    singleton on this bare-import path and is irrelevant to the keyless gate
    (exactly the B0 keyless test's isolation)."""
    import server.routes.stream_request_parser as parser_mod
    monkeypatch.setattr(
        parser_mod, "_resolve_agent_config",
        lambda data: {
            "provider": provider, "model": "llama3.2:1b",
            "api_key": api_key, "base_url": "http://localhost:11434/v1",
        },
    )
    monkeypatch.setattr(parser_mod, "model_supports_tool_calling", lambda m, record=None: False)
    return parser_mod.parse_stream_request({"message": "hi"})


def test_parser_400_spares_local_classes(monkeypatch):
    """Spec Sec 5: the parser empty-key 400 (:594) does NOT fire for a local
    class; it STILL fires for a cloud provider (mutant both ways)."""
    for provider in _LOCAL_CLASSES:
        config, api_key, err = _drive_parser_for_record(monkeypatch, provider, api_key="")
        assert err is None, f"{provider} empty key must not 400, got: {err}"
        assert api_key == ""

    import server.routes.stream_request_parser as parser_mod
    monkeypatch.setattr(
        parser_mod, "_resolve_agent_config",
        lambda data: {"provider": "openai", "model": "gpt-5", "api_key": ""},
    )
    _, _, err = parser_mod.parse_stream_request({"message": "hi"})
    assert err == {"error": "missing_field", "field": "api_key"}


# ===========================================================================
# TASK 2 -- Provider members + record-provider-wins + dispatch arms
# ===========================================================================


def test_provider_enum_carries_the_three_local_classes():
    """Spec Sec 2: three first-class local Provider members, values == the class
    strings so KEYLESS_PROVIDERS members round-trip to enum members (the override's
    single-source coupling, ADR-026)."""
    from server.engine_rebuild.model_router import Provider
    assert Provider.OLLAMA.value == "ollama"
    assert Provider.LMSTUDIO.value == "lmstudio"
    assert Provider.OPENAI_COMPAT.value == "openai_compat"
    for cls in _LOCAL_CLASSES:
        assert Provider(cls).value == cls


def test_local_record_provider_wins_over_model_shape(monkeypatch):
    """Spec Sec 5: a local id shape-detects UNKNOWN today; the RECORD provider must
    OVERRIDE the resolved config to the enum member -- and the record base_url rides
    the existing B0 thread onto the config."""
    from server.engine_rebuild.model_router import Provider, get_model_config
    # the bare local id would resolve UNKNOWN by shape -- the override must beat it
    assert get_model_config("llama3.2:1b").provider is Provider.UNKNOWN

    config, api_key, err = _drive_parser_for_record(monkeypatch, "ollama", api_key="")
    assert err is None
    assert config.model_config.provider is Provider.OLLAMA   # record won, not shape
    assert config.model_config.model_id == "llama3.2:1b"     # the id is preserved
    assert config.base_url == "http://localhost:11434/v1"    # B0 thread carries it


def test_cloud_records_unchanged_by_the_override(monkeypatch):
    """The override is local-class-scoped: an openai record resolves BYTE-IDENTICAL
    to today's get_model_config (mutant guard against a widened override)."""
    import server.routes.stream_request_parser as parser_mod
    from server.engine_rebuild.model_router import get_model_config
    monkeypatch.setattr(
        parser_mod, "_resolve_agent_config",
        lambda data: {"provider": "openai", "model": "gpt-5", "api_key": "sk-real"},
    )
    # isolate from the delegate-search resolve (touches the un-bootstrapped state)
    monkeypatch.setattr(parser_mod, "model_supports_tool_calling", lambda m, record=None: False)
    config, api_key, err = parser_mod.parse_stream_request({"message": "hi"})
    assert err is None
    assert config.model_config == get_model_config("gpt-5")   # unchanged, field-for-field


def _make_local_context(provider_enum, *, model_id="llama3.2:1b", api_key="",
                        base_url="http://localhost:11434/v1"):
    """A TurnContext for a local-class turn (test_nu / test_responses idiom)."""
    from server.engine_rebuild.model_router import ModelConfig
    from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
    from server.engine_rebuild.turn_handler import TurnContext
    model_config = ModelConfig(
        model_id=model_id, provider=provider_enum,
        max_output_tokens=4096, supports_thinking=False,
        supports_vision=False, supports_effort=False, context_window=8192,
    )
    return TurnContext(
        messages=({"role": "user", "content": "hi"},),
        system_blocks=("S",),
        enabled_tools=(),
        model_config=model_config,
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=0),
        effort_level=None,
        api_key=api_key,
        base_url=base_url,
    )


def _sentinel_stream(name, recorder):
    """An async-gen stub that records its selection + yields a marker TextDelta."""
    async def _fn(context):
        recorder.append(name)
        from server.engine_rebuild.stream_events import TextDelta
        yield TextDelta(text=name)
    return _fn


@pytest.mark.asyncio
@pytest.mark.parametrize("cls", list(_LOCAL_CLASSES))
async def test_local_providers_dispatch_to_the_compat_stream(cls, monkeypatch):
    """Spec Sec 5: each local class dispatches DIRECTLY to stream_openai (the compat
    wire), never to the Responses API."""
    from server.engine_rebuild import api_client
    from server.engine_rebuild.model_router import Provider
    from server.engine_rebuild.stream_events import TextDelta
    rec: list[str] = []
    monkeypatch.setattr("server.engine_rebuild.openai_stream.stream_openai",
                        _sentinel_stream("openai", rec))
    monkeypatch.setattr("server.engine_rebuild.responses_stream.stream_responses",
                        _sentinel_stream("responses", rec))
    ctx = _make_local_context(Provider(cls))
    texts = [e.text async for e in api_client.stream_api_call(ctx) if isinstance(e, TextDelta)]
    assert rec == ["openai"], f"{cls} must route to stream_openai, got {rec}"
    assert "responses" not in texts


@pytest.mark.asyncio
async def test_local_never_routes_to_responses_api(monkeypatch):
    """The local arms sit ABOVE/OUTSIDE the Provider.OPENAI fork: a local context
    whose model id WOULD look Responses-search-capable still lands on stream_openai,
    and model_web_search_capable is NEVER consulted on the local path."""
    from server.engine_rebuild import api_client
    from server.engine_rebuild.model_router import Provider
    from server.engine_rebuild.stream_events import TextDelta
    rec: list[str] = []
    consulted: list = []
    monkeypatch.setattr("server.engine_rebuild.openai_stream.stream_openai",
                        _sentinel_stream("openai", rec))
    monkeypatch.setattr("server.engine_rebuild.responses_stream.stream_responses",
                        _sentinel_stream("responses", rec))

    def _spy_capable(model_id, provider):
        consulted.append((model_id, provider))
        return True   # even if it WOULD say capable, the local arm must not ask

    monkeypatch.setattr("server.engine_rebuild.model_router.model_web_search_capable",
                        _spy_capable)
    # a search-capable-LOOKING id ("gpt-5") on a LOCAL provider record
    ctx = _make_local_context(Provider.OLLAMA, model_id="gpt-5")
    texts = [e.text async for e in api_client.stream_api_call(ctx) if isinstance(e, TextDelta)]
    assert rec == ["openai"]
    assert "responses" not in texts
    assert consulted == [], "local arm must NOT consult model_web_search_capable"


# ===========================================================================
# TASK 3 -- entry-guard conditional + runtime-named offline message (sec-14)
# ===========================================================================


class _CapturingResponse:
    status_code = 200

    async def aread(self):
        return b""

    async def aiter_lines(self):
        if False:
            yield ""
        return


class _CapturingStreamCM:
    async def __aenter__(self):
        return _CapturingResponse()

    async def __aexit__(self, *a):
        return False


class _CapturingHTTPClient:
    """httpx.AsyncClient stub capturing the outgoing headers (test_nu idiom)."""
    captured: dict = {}

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def stream(self, method, url, json=None, headers=None):
        _CapturingHTTPClient.captured = {"headers": dict(headers or {}), "url": url}
        return _CapturingStreamCM()


@pytest.mark.asyncio
async def test_openai_stream_keyless_proceeds_for_local_classes(monkeypatch):
    """Spec Sec 5: a local-class context with an EMPTY key does NOT raise
    missing_api_key -- it proceeds to a HEADERLESS request (no Authorization)."""
    from unittest import mock
    from server.engine_rebuild import openai_stream
    from server.engine_rebuild.model_router import Provider

    _CapturingHTTPClient.captured = {}
    fake_httpx = mock.MagicMock()
    fake_httpx.AsyncClient = _CapturingHTTPClient
    monkeypatch.setattr(openai_stream, "httpx", fake_httpx)

    ctx = _make_local_context(Provider.OLLAMA, api_key="",
                              base_url="http://localhost:11434/v1")
    # draining raises nothing -- the guard is conditional for local classes
    events = [e async for e in openai_stream.stream_openai(ctx)]
    assert all(getattr(e, "code", None) != "missing_api_key" for e in events)
    headers = _CapturingHTTPClient.captured.get("headers", {})
    assert "Authorization" not in headers, f"keyless local request leaked auth: {headers}"


def test_openai_stream_empty_key_still_raises_for_openai():
    """Mutant the other way: a CLOUD (openai) context with an empty key keeps the
    hard missing_api_key raise VERBATIM."""
    from server.engine_rebuild import openai_stream
    from server.engine_rebuild.stream_events import TurnError
    from server.engine_rebuild.model_router import Provider

    ctx = _make_local_context(Provider.OPENAI, api_key="", model_id="gpt-5", base_url="")

    async def _drain():
        async for _ in openai_stream.stream_openai(ctx):
            pass

    with pytest.raises(TurnError) as excinfo:
        asyncio.run(_drain())
    assert excinfo.value.code == "missing_api_key"


def test_other_six_stream_guards_are_verbatim():
    """Source tripwire: only openai_stream's guard becomes keyless-conditional.
    The OTHER SIX stream files keep their hard missing_api_key guard with NO
    KEYLESS/local reference (the mutants that must NOT change)."""
    import importlib
    import inspect
    for mod_name in ("anthropic_stream", "deepseek_stream", "google_stream",
                     "responses_stream", "vertex_stream", "xai_stream"):
        mod = importlib.import_module(f"server.engine_rebuild.{mod_name}")
        src = inspect.getsource(mod)
        assert "KEYLESS_PROVIDERS" not in src, (
            f"{mod_name} must stay verbatim -- no KEYLESS reference")
        assert "missing_api_key" in src, (
            f"{mod_name} lost its hard empty-key guard")


@pytest.mark.parametrize("cls,label", [
    ("ollama", "Ollama"),
    ("lmstudio", "LM Studio"),
    ("openai_compat", "the local endpoint"),
])
def test_local_connection_refused_names_the_runtime(cls, label):
    """Spec Sec 8: a connection failure on a local-class turn maps to an honest,
    runtime-named message (runtime + base_url + 'is it running?'); the key is
    NEVER echoed."""
    import httpx
    from server.engine_rebuild.openai_stream import _local_connection_error_message
    from server.engine_rebuild.model_router import Provider

    ctx = _make_local_context(Provider(cls), api_key="sk-must-not-appear",
                              base_url="http://localhost:11434/v1")
    msg = _local_connection_error_message(httpx.ConnectError("Connection refused"), ctx)
    assert label in msg
    assert "http://localhost:11434/v1" in msg
    assert "is it running?" in msg
    assert "sk-must-not-appear" not in msg


def test_cloud_connection_errors_keep_generic_wording():
    """Spec Sec 8 (mutant the other way): a CLOUD context's connection error keeps
    today's raw-provider-string wording BYTE-IDENTICAL."""
    import httpx
    from server.engine_rebuild.openai_stream import _local_connection_error_message
    from server.engine_rebuild.model_router import Provider

    ctx = _make_local_context(Provider.OPENAI, api_key="sk-x", model_id="gpt-5", base_url="")
    exc = httpx.ConnectError("some raw transport detail")
    assert _local_connection_error_message(exc, ctx) == str(exc)

# ===========================================================================
# LIVE-SMOKE DEFECT (2026-07-14): the local compat chat URL missed /v1
# ===========================================================================

def test_local_chat_url_joins_v1_chat_completions():
    """LIVE-SMOKE CATCH (B6-a seal smoke, curl-confirmed): a local record stores
    base_url as the ROOT (enumeration needs root + /api/tags), but the compat
    chat endpoint is <root>/v1/chat/completions -- the old '<base>/chat/
    completions' join 404'd against real Ollama. Fake transports could never see
    this; THIS test pins the URL shape. Idempotent: an operator-entered /v1 base
    (vLLM convention) must not double up."""
    from server.engine_rebuild.openai_stream import _effective_chat_url
    assert _effective_chat_url("http://localhost:11434", keyless=True) ==         "http://localhost:11434/v1/chat/completions"
    assert _effective_chat_url("http://localhost:11434/", keyless=True) ==         "http://localhost:11434/v1/chat/completions"
    # idempotent on an already-/v1 base (the vLLM/LM-Studio paste convention)
    assert _effective_chat_url("http://box:8000/v1", keyless=True) ==         "http://box:8000/v1/chat/completions"


def test_cloud_chat_url_join_is_byte_identical():
    """The cloud path never changes: default URL when no base; the bare
    '<base>/chat/completions' append for cloud overrides (cloud bases carry
    their own /v1 by convention -- api.openai.com/v1)."""
    from server.engine_rebuild.openai_stream import _effective_chat_url, _OPENAI_CHAT_URL
    assert _effective_chat_url(None) == _OPENAI_CHAT_URL
    assert _effective_chat_url("") == _OPENAI_CHAT_URL
    assert _effective_chat_url("https://api.openai.com/v1") ==         "https://api.openai.com/v1/chat/completions"


def test_compaction_local_sdk_base_carries_v1(monkeypatch):
    """The SAME defect in the compaction arm: the openai SDK appends
    /chat/completions to ITS base_url, so a keyless local class must hand it
    <root>/v1 (idempotent), while cloud arms stay byte-identical."""
    import asyncio
    from server.engine_rebuild.model_router import Provider
    from server.engine_rebuild import compact_service, microcompact_service

    for svc in (compact_service, microcompact_service):
        captured = {}

        class _FakeCompletions:
            async def create(self, **kw):
                class _R:  # minimal response shape
                    choices = []
                return _R()

        class _FakeChat:
            completions = _FakeCompletions()

        class _FakeAsyncOpenAI:
            def __init__(self, **kw):
                captured.update(kw)
                self.chat = _FakeChat()

        import types
        monkeypatch.setitem(
            __import__("sys").modules, "openai",
            types.SimpleNamespace(AsyncOpenAI=_FakeAsyncOpenAI),
        )
        asyncio.run(svc._call_openai_compatible(
            "p", "gemma4:e4b", Provider.OLLAMA, "",
            agent_base_url="http://localhost:11434",
        ))
        assert captured.get("base_url") == "http://localhost:11434/v1", (
            f"{svc.__name__}: keyless SDK base must be <root>/v1, got "
            f"{captured.get('base_url')!r}")
        # idempotent: an already-/v1 agent_base_url must not double
        captured.clear()
        asyncio.run(svc._call_openai_compatible(
            "p", "m", Provider.OPENAI_COMPAT, "",
            agent_base_url="http://box:8000/v1",
        ))
        assert captured.get("base_url") == "http://box:8000/v1"
