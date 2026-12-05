"""Compaction slice C-10 (MM2 + the C62 header latch).

MM2 -- every provider that routes requests to a per-server cache is told which
chat a request belongs to, so the turns of one chat land where that chat's
cache lives. Vendor sources, re-read for this slice on 2026-09-25:

* xAI, "Maximizing Cache Hits":
  https://docs.x.ai/developers/advanced-api-usage/prompt-caching/maximizing-cache-hits
  Chat Completions: "The `x-grok-conv-id` HTTP header routes requests with the
  same conversation ID to the same server." Responses: "use the
  `prompt_cache_key` field directly in the request body. It functions
  identically to setting `x-grok-conv-id`".
* OpenAI, "Prompt caching":
  https://developers.openai.com/api/docs/guides/prompt-caching
  "On models before GPT-5.6, use a stable `prompt_cache_key` for requests that
  share a reusable prefix"; on GPT-5.6 and later the key is "Optional for
  separate cache accounting".
* Azure OpenAI, "Prompt caching":
  https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/prompt-caching
  "On GPT-5.6 models and later model families, set the prompt_cache_key
  parameter and reuse the same key for requests that share long, common prompt
  prefixes."
* Anthropic caches by explicit `cache_control` markers and documents no
  routing key, so it gets neither.

C62 (header half) -- an engine-added beta header, once sent in a chat, keeps
being sent until the chat's next compaction; a user-chosen setting still
applies at once. C-1's `compaction/state.py` had not merged when this slice
ran, so the latch lives in its own module, `cache_header_latch.py`.

Every provider is stubbed: the httpx client is replaced by a recorder, no key
is read and nothing leaves the machine (D43).
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import threading

import pytest

from server.engine_rebuild import cache_header_latch as latch
from server.engine_rebuild.api_headers import (
    FAST_MODE_HEADER,
    INTERLEAVED_THINKING_HEADER,
    registered_beta_headers,
)
from server.engine_rebuild.cache_routing import (
    PROMPT_CACHE_KEY_FIELD,
    XAI_CONV_ID_HEADER,
    cache_routing_key,
)
from server.engine_rebuild.model_router import Provider, get_model_config
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.turn_handler import TurnContext

SESSION = "chat-7f3a-0001"
OTHER_SESSION = "chat-7f3a-0002"
AZURE_BASE = "https://res.openai.azure.com/openai/v1?api-version=preview"


# ---------------------------------------------------------------------------
# The recording transport (no network)
# ---------------------------------------------------------------------------

class _EmptyResponse:
    status_code = 200

    async def aread(self):
        return b""

    async def aiter_lines(self):
        if False:  # pragma: no cover -- an empty stream
            yield ""


class _StreamCM:
    async def __aenter__(self):
        return _EmptyResponse()

    async def __aexit__(self, *a):
        return False


class _Recorder:
    calls: list = []

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def stream(self, method, url, json=None, headers=None):
        type(self).calls.append({"url": url, "json": dict(json or {}),
                                 "headers": dict(headers or {})})
        return _StreamCM()


@pytest.fixture
def recorder(monkeypatch):
    import server.engine_rebuild.openai_stream as openai_stream
    import server.engine_rebuild.responses_stream as responses_stream
    import server.engine_rebuild.xai_stream as xai_stream

    _Recorder.calls = []
    for mod in (openai_stream, responses_stream, xai_stream):
        monkeypatch.setattr(mod.httpx, "AsyncClient", _Recorder)
    return _Recorder


@pytest.fixture(autouse=True)
def _fresh_latch():
    latch.reset_header_latch()
    yield
    latch.reset_header_latch()


def _ctx(model_id: str, *, session: str | None = SESSION, provider: Provider | None = None,
         base_url: str = "", api_key: str = "stub-key",
         thinking: ThinkingSpec | None = None, fast: bool = False) -> TurnContext:
    config = get_model_config(model_id)
    if provider is not None:
        config = dataclasses.replace(config, provider=provider)
    return TurnContext(
        messages=({"role": "user", "content": [{"type": "text", "text": "hi"}]},),
        system_blocks=("S",),
        enabled_tools=(),
        model_config=config,
        thinking_spec=thinking or ThinkingSpec(mode=ThinkingMode.DISABLED),
        session_id=session,
        is_fast_mode=fast,
        api_key=api_key,
        base_url=base_url,
    )


def _drain(stream_fn, context) -> None:
    async def run():
        async for _event in stream_fn(context):
            pass
    asyncio.run(run())


def _one_call(recorder) -> dict:
    assert len(recorder.calls) == 1, recorder.calls
    return recorder.calls[0]


def _wire_text(call: dict) -> str:
    return json.dumps(call["json"], sort_keys=True) + json.dumps(call["headers"], sort_keys=True)


# ---------------------------------------------------------------------------
# MM2: the routing key per provider
# ---------------------------------------------------------------------------

def _send_xai_chat(ctx):
    from server.engine_rebuild.xai_stream import stream_xai
    _drain(stream_xai, ctx)


def _send_responses(ctx):
    from server.engine_rebuild.responses_stream import stream_responses
    _drain(stream_responses, ctx)


def _send_local(ctx):
    from server.engine_rebuild.openai_stream import stream_openai
    _drain(stream_openai, ctx)


# (case, model, provider override, base_url, sender, expect header, expect body key)
ROUTES = [
    ("xai-chat", "grok-3", None, "", _send_xai_chat, True, False),
    ("xai-responses", "grok-4", None, "", _send_responses, False, True),
    ("openai-pre-5.6", "gpt-5", None, "", _send_responses, False, True),
    ("openai-5.6", "gpt-5.6", Provider.OPENAI, "", _send_responses, False, True),
    ("azure-5.6", "gpt-5.6", Provider.OPENAI, AZURE_BASE, _send_responses, False, True),
    ("ollama", "llama3.1:8b", Provider.OLLAMA, "http://localhost:11434/v1", _send_local, False, False),
    ("lmstudio", "qwen2.5-7b", Provider.LMSTUDIO, "http://localhost:1234/v1", _send_local, False, False),
    ("openai_compat", "my-model", Provider.OPENAI_COMPAT, "http://localhost:8000/v1", _send_local, False, False),
]


@pytest.mark.parametrize("case,model,prov,base,send,want_header,want_body",
                         ROUTES, ids=[r[0] for r in ROUTES])
def test_mm2_routing_key_sent_per_provider(recorder, case, model, prov, base, send,
                                           want_header, want_body):
    ctx = _ctx(model, provider=prov, base_url=base)
    send(ctx)
    call = _one_call(recorder)
    key = cache_routing_key(SESSION)
    assert key
    assert (call["headers"].get(XAI_CONV_ID_HEADER) == key) is want_header, case
    assert (XAI_CONV_ID_HEADER in call["headers"]) is want_header, case
    assert (call["json"].get(PROMPT_CACHE_KEY_FIELD) == key) is want_body, case
    assert (PROMPT_CACHE_KEY_FIELD in call["json"]) is want_body, case
    # the raw chat id never leaves the machine; only its opaque derivative
    assert SESSION not in _wire_text(call), case


def test_mm2_anthropic_sends_neither():
    from server.engine_rebuild.anthropic_stream import _build_request_params

    params = _build_request_params(_ctx("claude-opus-5-5"))
    wire = json.dumps(params, sort_keys=True, default=str)
    assert PROMPT_CACHE_KEY_FIELD not in wire
    assert XAI_CONV_ID_HEADER not in wire
    assert SESSION not in wire


@pytest.mark.parametrize("session", [None, "", "   "])
@pytest.mark.parametrize("case,model,prov,base,send,_h,_b",
                         [r for r in ROUTES if r[5] or r[6]], ids=[r[0] for r in ROUTES if r[5] or r[6]])
def test_mm2_no_session_means_no_key(recorder, session, case, model, prov, base, send, _h, _b):
    """A turn with no chat to belong to sends no key at all -- never a shared
    placeholder that would pile every such turn onto one cache server."""
    send(_ctx(model, session=session, provider=prov, base_url=base))
    call = _one_call(recorder)
    assert XAI_CONV_ID_HEADER not in call["headers"], case
    assert PROMPT_CACHE_KEY_FIELD not in call["json"], case


def test_mm2_key_is_stable_per_chat_distinct_across_chats_and_opaque():
    a1, a2, b = cache_routing_key(SESSION), cache_routing_key(SESSION), cache_routing_key(OTHER_SESSION)
    assert a1 == a2                      # every turn and every retry of one chat
    assert a1 != b                       # two chats never share a key
    assert SESSION not in a1             # opaque
    assert len(a1) <= 64                 # inside any vendor length limit
    assert a1.isascii() and " " not in a1
    assert cache_routing_key(None) is None
    assert cache_routing_key("  ") is None


def test_mm2_same_chat_two_turns_same_key_on_the_wire(recorder):
    from server.engine_rebuild.xai_stream import stream_xai
    _drain(stream_xai, _ctx("grok-3"))
    _drain(stream_xai, _ctx("grok-3"))
    _drain(stream_xai, _ctx("grok-3", session=OTHER_SESSION))
    keys = [c["headers"][XAI_CONV_ID_HEADER] for c in recorder.calls]
    assert keys[0] == keys[1] != keys[2]


# ---------------------------------------------------------------------------
# C62: engine-added cache-keyed headers latched until the next compaction
# ---------------------------------------------------------------------------

_THINK_ON = ThinkingSpec(mode=ThinkingMode.ENABLED, budget_tokens=4_000)
_PRE_GA = "claude-sonnet-4-5"  # thinking on this model rides the interleaved beta


def _betas(ctx) -> list[str]:
    from server.engine_rebuild.anthropic_stream import _build_request_params

    raw = _build_request_params(ctx).get("extra_headers", {}).get("anthropic-beta", "")
    return [h.strip() for h in raw.split(",") if h.strip()]


def test_engine_added_cache_headers_latched_until_compaction():
    # turn 1: thinking on -> the engine adds the interleaved beta
    assert INTERLEAVED_THINKING_HEADER in _betas(_ctx(_PRE_GA, thinking=_THINK_ON))
    # turn 2, same chat, thinking off: the header stays (latched)
    assert INTERLEAVED_THINKING_HEADER in _betas(_ctx(_PRE_GA))
    # control: another chat with thinking off never had it
    assert INTERLEAVED_THINKING_HEADER not in _betas(_ctx(_PRE_GA, session=OTHER_SESSION))
    # the chat compacts: the prefix is rewritten anyway, the latch lets go
    latch.release_on_compaction(SESSION)
    assert INTERLEAVED_THINKING_HEADER not in _betas(_ctx(_PRE_GA))
    # and it latches again the next time the engine needs it
    assert INTERLEAVED_THINKING_HEADER in _betas(_ctx(_PRE_GA, thinking=_THINK_ON))
    assert INTERLEAVED_THINKING_HEADER in _betas(_ctx(_PRE_GA))


def test_latch_does_not_hold_a_user_chosen_setting():
    """Fast mode is the user's choice; turning it off applies at once."""
    assert FAST_MODE_HEADER in _betas(_ctx(_PRE_GA, fast=True))
    assert FAST_MODE_HEADER not in _betas(_ctx(_PRE_GA))


def test_latch_starts_fresh_when_the_chat_changes_model():
    """The cache is per model, so a model switch already starts a new prefix;
    carrying the old model's betas to a new model would send headers the new
    model was never checked against."""
    assert INTERLEAVED_THINKING_HEADER in _betas(_ctx(_PRE_GA, thinking=_THINK_ON))
    assert INTERLEAVED_THINKING_HEADER not in _betas(_ctx("claude-opus-4-8"))


def test_latch_without_a_chat_is_a_pass_through():
    assert INTERLEAVED_THINKING_HEADER in _betas(_ctx(_PRE_GA, session=None, thinking=_THINK_ON))
    assert INTERLEAVED_THINKING_HEADER not in _betas(_ctx(_PRE_GA, session=None))
    assert latch.latched_chat_count() == 0


def test_latched_output_keeps_registry_order_and_no_duplicates():
    order = registered_beta_headers()
    got = latch.latch_beta_headers(SESSION, "m", list(reversed(order)))
    assert got == [h for h in order if h in got]
    assert len(got) == len(set(got))


def test_every_registered_beta_header_is_classified():
    """Enforcer (ADR-072): a new beta header cannot ship without a decision on
    whether the latch holds it."""
    registry = set(registered_beta_headers())
    latched, unlatched = set(latch.LATCHED_HEADERS), set(latch.UNLATCHED_HEADERS)
    assert latched.isdisjoint(unlatched)
    assert latched | unlatched == registry
    assert all(reason.strip() for reason in latch.UNLATCHED_HEADERS.values())


def test_latch_memory_is_bounded():
    for i in range(latch.MAX_LATCHED_CHATS + 50):
        latch.latch_beta_headers(f"chat-{i}", "m", [INTERLEAVED_THINKING_HEADER])
    assert latch.latched_chat_count() == latch.MAX_LATCHED_CHATS
    # the most recent chat survives eviction; the oldest does not
    newest = f"chat-{latch.MAX_LATCHED_CHATS + 49}"
    assert latch.latch_beta_headers(newest, "m", []) == [INTERLEAVED_THINKING_HEADER]
    assert latch.latch_beta_headers("chat-0", "m", []) == []


def test_latch_is_safe_across_threads():
    def worker(n):
        for i in range(200):
            latch.latch_beta_headers(f"t{n}-{i % 20}", "m", [INTERLEAVED_THINKING_HEADER])
            latch.release_on_compaction(f"t{n}-{(i + 7) % 20}")
    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert 0 <= latch.latched_chat_count() <= 160
