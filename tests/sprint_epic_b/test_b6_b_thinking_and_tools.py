"""Epic B Slice B6-b -- LOCAL THINKING ALIAS + TOOL-CAPABILITY AXIS.

Oracle (ADR-022): the B6 design spec
(docs/superpowers/specs/2026-07-13-epic-b6-local-llm-design.md) Sec 6 (the measured
`delta.reasoning` alias, keyless-scoped) + Sec 7 (capability posture) + the plan's
DISPATCH B6-b section + the 2026-07-14 empirical probe FACTS (Ollama /v1 streams
thinking under `delta.reasoning`; `/api/show` capabilities carry "tools"/"thinking")
-- NEVER the code under test. Zero live network: every drive uses a decoded chunk
dict or a fake httpx transport.

Two surfaces:
  1 -- the keyless-scoped `delta.reasoning` -> ThinkingDelta alias in openai_stream
       (the DEFECT-2 sec-14 bright line; cloud paths MUST stay byte-identical).
  2 -- discover_ollama enriches each DiscoveredModel with tool_calling /
       thinking_supported from a per-model /api/show `capabilities` read
       (never-raise: an unreachable /api/show floors, never a false positive).
"""
from __future__ import annotations

import asyncio
import inspect

import pytest

from server.engine_rebuild.openai_stream import _dispatch_chunk, stream_openai
from server.engine_rebuild.stream_events import TextDelta, ThinkingDelta
from server.engine_rebuild.usage_gate import UsageGate


# ===========================================================================
# TASK 1 -- the keyless-scoped delta.reasoning thinking alias (sec-14 core)
# ===========================================================================

def _chunk(delta: dict) -> dict:
    """Wrap a single delta into the minimal decoded SSE chunk shape."""
    return {"choices": [{"delta": delta}]}


def _thinks(events):
    return [e for e in events if isinstance(e, ThinkingDelta)]


def _texts(events):
    return [e for e in events if isinstance(e, TextDelta)]


def test_keyless_reasoning_field_maps_to_thinking_delta():
    """The measured fact: Ollama /v1 streams thinking under delta.reasoning. A
    keyless chunk carrying delta.reasoning='Okay' -> exactly one ThinkingDelta."""
    events = _dispatch_chunk(_chunk({"reasoning": "Okay"}), {}, UsageGate(), keyless=True)
    thinks = _thinks(events)
    assert len(thinks) == 1, f"expected one ThinkingDelta, got {events}"
    assert thinks[0].thinking == "Okay"


def test_cloud_reasoning_field_is_ignored():
    """THE sec-14 mutant (DEFECT-2 bright line): a NON-keyless (cloud) chunk carrying
    a stray delta.reasoning field must emit ZERO ThinkingDelta -- cloud paths stay
    byte-identical. The alias is keyless-scoped; a global map would fire a phantom
    bubble on any cloud provider that ever put a `reasoning` key on its delta."""
    events = _dispatch_chunk(_chunk({"reasoning": "x"}), {}, UsageGate(), keyless=False)
    assert _thinks(events) == [], f"cloud path leaked a reasoning bubble: {events}"


def test_reasoning_content_default_keyless_is_cloud_byte_identical():
    """The keyless param DEFAULTS to False so every existing (cloud) call site is
    untouched: the stray delta.reasoning is ignored without passing the flag."""
    events = _dispatch_chunk(_chunk({"reasoning": "x"}), {}, UsageGate())
    assert _thinks(events) == []


def test_reasoning_content_still_maps_for_both():
    """The pre-existing delta.reasoning_content -> ThinkingDelta map is UNCHANGED and
    unconditional: cloud reasoning models (o-series / GPT-5) keep their bubble
    regardless of the keyless flag."""
    for keyless in (True, False):
        events = _dispatch_chunk(
            _chunk({"reasoning_content": "deep"}), {}, UsageGate(), keyless=keyless,
        )
        thinks = _thinks(events)
        assert len(thinks) == 1 and thinks[0].thinking == "deep", \
            f"reasoning_content map broke at keyless={keyless}: {events}"


def test_reasoning_and_content_separate():
    """The two channels stay disjoint: a keyless chunk with BOTH reasoning + content
    yields one ThinkingDelta and one TextDelta, never conflated into one."""
    events = _dispatch_chunk(
        _chunk({"reasoning": "th", "content": "ans"}), {}, UsageGate(), keyless=True,
    )
    thinks, texts = _thinks(events), _texts(events)
    assert len(thinks) == 1 and thinks[0].thinking == "th"
    assert len(texts) == 1 and texts[0].text == "ans"


def test_keyless_alias_does_not_double_emit_reasoning_content():
    """A keyless chunk carrying ONLY reasoning_content still emits exactly one bubble
    -- the alias reads delta.reasoning (a DIFFERENT field), so it never duplicates the
    reasoning_content map. One bubble per reasoning token."""
    events = _dispatch_chunk(_chunk({"reasoning_content": "one"}), {}, UsageGate(), keyless=True)
    assert len(_thinks(events)) == 1


def test_stream_openai_threads_keyless_into_dispatch_chunk():
    """The _keyless bool computed at the entry guard is THREADED into the single
    _dispatch_chunk call site (source tripwire: the alias is dead without the thread).
    Mutant: drop `keyless=_keyless` and the local bubble never renders."""
    src = inspect.getsource(stream_openai)
    # Target the _dispatch_chunk call specifically -- `keyless=_keyless` already
    # appears at the _effective_chat_url call, so match the dispatch call site.
    assert "_dispatch_chunk(parsed, pending, usage_gate, keyless=_keyless)" in src, \
        "stream_openai must thread the in-scope _keyless bool into _dispatch_chunk"


# ===========================================================================
# TASK 2 -- tool_calling / thinking_supported axes from /api/show
# ===========================================================================

class _Resp:
    def __init__(self, status=200, payload=None):
        self.status_code = status
        self._p = payload if payload is not None else {}

    def json(self):
        return self._p

    def raise_for_status(self):
        if self.status_code >= 400:
            import httpx
            raise httpx.HTTPStatusError("err", request=None, response=None)


def _install_ollama_client(monkeypatch, *, tags, caps_map=None, show_raises=False):
    """Point local.httpx.AsyncClient at a fake that answers /api/tags (GET) and
    /api/show (POST). Returns (show_calls) so tests tripwire the enrichment shape.
    The REAL exception classes stay in place so the adapter's except-clauses catch."""
    import server.engine_rebuild.capabilities.adapters.local as loc
    show_calls: list = []

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, **k):
            if url.endswith("/api/tags"):
                return _Resp(200, {"models": [{"name": n} for n in tags]})
            if url.endswith("/v1/models"):
                return _Resp(200, {"data": [{"id": n} for n in tags]})
            return _Resp(404, {})

        async def post(self, url, **k):
            model = (k.get("json") or {}).get("model")
            show_calls.append((url, model))
            if show_raises:
                import httpx
                raise httpx.ConnectError("Connection refused")
            caps = (caps_map or {}).get(model, [])
            return _Resp(200, {"capabilities": caps})

    monkeypatch.setattr(loc.httpx, "AsyncClient", _Client)
    return show_calls


def _discover_ollama(base="http://localhost:11434"):
    import server.engine_rebuild.capabilities.adapters.local as loc
    return asyncio.run(loc.discover_ollama("", base))


def test_ollama_capabilities_tools_sets_tool_calling(monkeypatch):
    """/api/show reports "tools" in capabilities -> the DiscoveredModel axis
    tool_calling is authoritatively True (real per-model signal, closes the a2
    interim floor honestly)."""
    calls = _install_ollama_client(
        monkeypatch, tags=["llama3.2:1b"],
        caps_map={"llama3.2:1b": ["completion", "tools"]},
    )
    models = _discover_ollama()
    assert calls and calls[0][0].endswith("/api/show") and calls[0][1] == "llama3.2:1b"
    assert models[0].axes.get("tool_calling") is True


def test_ollama_capabilities_without_tools_floors(monkeypatch):
    """/api/show answers but capabilities lack "tools" -> tool_calling is an explicit
    authoritative False (the runtime answered; the signal is real, not absent)."""
    _install_ollama_client(
        monkeypatch, tags=["qwen3:0.6b"],
        caps_map={"qwen3:0.6b": ["completion", "thinking"]},
    )
    models = _discover_ollama()
    assert models[0].axes.get("tool_calling") is False


def test_thinking_capability_sets_thinking_supported(monkeypatch):
    """/api/show reports "thinking" -> thinking_supported axis True; a model without
    it reads False."""
    _install_ollama_client(
        monkeypatch, tags=["qwen3:0.6b", "llama3.2:1b"],
        caps_map={"qwen3:0.6b": ["completion", "thinking"],
                  "llama3.2:1b": ["completion", "tools"]},
    )
    by_id = {m.model_id: m for m in _discover_ollama()}
    assert by_id["qwen3:0.6b"].axes.get("thinking_supported") is True
    assert by_id["llama3.2:1b"].axes.get("thinking_supported") is False


def test_ollama_show_unreachable_floors_no_false_positive(monkeypatch):
    """Never-raise safety: an unreachable / erroring /api/show yields the FLOOR (axis
    keys omitted) -- discover_ollama does NOT raise, and tool_calling is NEVER a
    false positive. /api/tags succeeded, so the model list still enumerates."""
    _install_ollama_client(monkeypatch, tags=["llama3.2:1b"], show_raises=True)
    models = _discover_ollama()  # must not raise
    assert [m.model_id for m in models] == ["llama3.2:1b"]
    assert models[0].axes.get("tool_calling") is not True
    assert "tool_calling" not in models[0].axes  # floor stands (no live override)


def test_ollama_tags_unreachable_still_raises(monkeypatch):
    """The honest-absence contract is UNTOUCHED: an unreachable /api/tags (the
    enumeration itself) still RAISES so the refresh path flows to the no-absence
    branch -- the /api/show never-raise floor must not swallow the enumeration error."""
    import server.engine_rebuild.capabilities.adapters.local as loc

    class _DownClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, **k):
            import httpx
            raise httpx.ConnectError("Connection refused")

    monkeypatch.setattr(loc.httpx, "AsyncClient", _DownClient)
    import httpx
    with pytest.raises(httpx.ConnectError):
        _discover_ollama()


def test_openai_compat_keeps_floor_no_api_show(monkeypatch):
    """openai_compat / lmstudio have NO /api/show -> discover_openai_compat enriches
    nothing (empty axes, floor stands) and issues ZERO /api/show POSTs."""
    import server.engine_rebuild.capabilities.adapters.local as loc
    calls = _install_ollama_client(
        monkeypatch, tags=["mixtral"], caps_map={"mixtral": ["tools"]},
    )
    models = asyncio.run(loc.discover_openai_compat("", "http://192.168.1.50:8000"))
    assert [m.model_id for m in models] == ["mixtral"]
    assert models[0].axes == {}
    assert calls == [], f"openai_compat must not probe /api/show: {calls}"
