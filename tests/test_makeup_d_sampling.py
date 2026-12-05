"""aimakeup part d -- the person's temperature and top-p reach every Rebuild bridge.

Plan: docs/PLANS/ide-chat-experience/2026-11-27-aimakeup-build-your-ai-from-five-layers.md
("Part d" and "Part d, re-read against master 13f22a1a4", its Inputs table).

The values were saved on the agent and never sent. Now ``sampling.sampling_for``
reads them against the model's capability profile (never a model-name list),
each bridge calls ``sampling.apply_sampling`` on the request it built just
before ``tap_wire``, and ``api_client.stream_api_call`` sends through
``sampling.send_with_sampling``: a value the provider refuses anyway is sent
again without it, with one plain note, and the turn completes.

No network: every bridge is stopped at its ``tap_wire`` (what it would send),
and the refusal tests use fake bridges raising the TurnError a real one raises.
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from server.engine_rebuild import api_client, sampling
from server.engine_rebuild.model_router import Provider, get_model_config
from server.engine_rebuild.reasoning_notice import (
    WIRE_ANTHROPIC, WIRE_CHAT, WIRE_GOOGLE, WIRE_RESPONSES, WIRE_VERTEX,
)
from server.engine_rebuild.request_self_heal import (
    ANTHROPIC, anthropic_named_field, reset_self_heal_memory, run_with_self_heal,
)
from server.engine_rebuild.stream_events import ModelNotice, TextDelta, TurnComplete, TurnError
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.turn_handler import TurnContext, stream_turn
from server.engine_rebuild.workload import WorkloadKind

ROOT = Path(__file__).resolve().parents[1]
HAIKU3 = "claude-3-haiku"         # manifest: temperature 0-1, no thinking
GPT4O = "gpt-4o"                  # manifest: temperature 0-2, no reasoning
GROK = "grok-4-fast"              # manifest: temperature 0-2
DEEPSEEK = "deepseek-chat"
GEMINI = "gemini-2.0-flash"       # manifest: temperature 0-2, no thinking
UNKNOWN = "totally-new-model-x9"  # no row: the floor profile


@pytest.fixture(autouse=True)
def _fresh_memory(tmp_path, monkeypatch):
    monkeypatch.setenv("HYPERRELAY_RELAY_DIR", str(tmp_path / "relay"))
    sampling.reset_sampling_memory()
    reset_self_heal_memory()
    yield
    sampling.reset_sampling_memory()
    reset_self_heal_memory()


def _cfg(model, provider=None):
    cfg = get_model_config(model)
    return dataclasses.replace(cfg, provider=provider) if provider is not None else cfg


def _ctx(model=HAIKU3, params=None, provider=None, session="md-chat",
         thinking=ThinkingMode.DISABLED, key="sk-md-test"):
    cfg = _cfg(model, provider)
    return TurnContext(
        messages=({"role": "user", "content": "hello"},),
        system_blocks=("system",),
        enabled_tools=(),
        model_config=cfg,
        thinking_spec=ThinkingSpec(mode=thinking),
        workload_kind=WorkloadKind.INTERACTIVE,
        session_id=session,
        api_key=key,
        sampling=sampling.sampling_for(params or {}, cfg),
    )


def _collect(agen):
    async def _run():
        return [e async for e in agen]
    return asyncio.run(_run())


def _notes(events):
    return [e.text for e in events if isinstance(e, ModelNotice)]


# ===========================================================================
# The agent's values against the model's profile (Inputs rows 1-3)
# ===========================================================================

@pytest.mark.parametrize("params", [{}, {"temperature": None, "top_p": None}, None, "junk"])
def test_md_unset_not_sent(params):
    """Never set: nothing is sent, the provider's own default stays."""
    assert sampling.sampling_for(params, _cfg(HAIKU3)) is None
    ctx = _ctx(HAIKU3)
    built = sampling.apply_sampling(ctx, WIRE_ANTHROPIC, {"model": HAIKU3})
    assert "temperature" not in built and "top_p" not in built
    # the default TurnContext carries no sampling at all
    bare = dataclasses.replace(ctx, sampling=None)
    assert sampling.apply_sampling(bare, WIRE_CHAT, {"model": "m"}) == {"model": "m"}


@pytest.mark.parametrize("junk", ["0.7", True, False, float("nan"), float("inf"),
                                  -float("inf"), [0.5], {"v": 1}, b"1"])
def test_md_junk_not_sent(junk):
    """A string, a bool, NaN, infinity or a container is junk: not sent."""
    assert sampling.sampling_for({"temperature": junk, "top_p": junk}, _cfg(GPT4O)) is None
    # junk beside a good value leaves the good one alone
    got = sampling.sampling_for({"temperature": junk, "top_p": 0.5}, _cfg(GPT4O))
    assert got.temperature is None and got.top_p == 0.5


@pytest.mark.parametrize("model,asked,want", [
    (HAIKU3, 5, 1.0),      # above the model's max: its max
    (HAIKU3, -1, 0.0),     # below zero: zero
    (GPT4O, 2.5, 2.0),
    (GPT4O, 0.7, 0.7),     # inside: unchanged
    (GPT4O, 0, 0.0),       # zero is a value, not "unset"
])
def test_md_clamped(model, asked, want):
    got = sampling.sampling_for({"temperature": asked, "top_p": asked}, _cfg(model))
    assert got.temperature == want
    assert got.top_p == max(0.0, min(1.0, asked))
    built = sampling.apply_sampling(_ctx(model, {"temperature": asked}), WIRE_CHAT, {})
    assert built["temperature"] == want


def test_md_unknown_model_floor():
    """An unknown model gets the floor profile's answer, never a crash; an
    unknown wire writes nothing."""
    cfg = _cfg(UNKNOWN)
    assert cfg.provider is Provider.UNKNOWN
    got = sampling.sampling_for({"temperature": 9, "top_p": 0.4}, cfg)
    assert got.temperature == cfg.temperature_max and got.top_p == 0.4
    built = sampling.apply_sampling(_ctx(UNKNOWN, {"temperature": 0.3}), WIRE_CHAT, {})
    assert built == {"temperature": 0.3}
    # a wire nobody wrote a rule for: nothing sent (the safe side), no raise
    assert sampling.apply_sampling(_ctx(UNKNOWN, {"temperature": 0.3}), "carrier-pigeon", {}) == {}
    # a profile that is not a profile at all
    assert sampling.sampling_for({"temperature": 0.3}, None) is None
    assert sampling.sampling_for({"temperature": 0.3}, object()) is None


@pytest.mark.parametrize("model", ["deepseek-reasoner", "gemini-4-argon"])
def test_md_unsupported_not_sent(model):
    """temperature_max None (the profile says the model does not take it):
    neither value is sent -- top-p follows the temperature axis, there is no
    separate profile axis for it."""
    cfg = _cfg(model)
    assert cfg.temperature_max is None
    assert sampling.sampling_for({"temperature": 0.5, "top_p": 0.5}, cfg) is None
    no_max = dataclasses.replace(_cfg(GPT4O), temperature_max=None)
    assert sampling.sampling_for({"temperature": 0.5}, no_max) is None
    # negative: the same values on a model that takes them are sent
    assert sampling.sampling_for({"temperature": 0.5}, _cfg(GPT4O)).temperature == 0.5


def test_md_parser_threads_sampling(monkeypatch):
    """The real parser reads the agent's parameters into the loop config, and
    the loop hands them to every TurnContext it builds."""
    import server.routes.stream_request_parser as parser_mod
    from server.engine_rebuild.agent_loop import _build_turn_context

    def parse(parameters):
        record = {"provider": "openai", "model": GPT4O, "api_key": "sk-test"}
        if parameters is not None:
            record["parameters"] = parameters
        monkeypatch.setattr(parser_mod, "_resolve_agent_config", lambda data: record)
        monkeypatch.setattr(parser_mod, "model_supports_tool_calling", lambda *a, **k: False)
        config, _key, err = parser_mod.parse_stream_request({"message": "hi"})
        assert err is None, err
        return config

    config = parse({"temperature": 3.0, "top_p": 0.25})
    assert (config.sampling.temperature, config.sampling.top_p) == (2.0, 0.25)
    turn = _build_turn_context(config, ("system",))
    assert turn.sampling is config.sampling
    assert parse(None).sampling is None
    assert parse({"reasoning_effort": "high"}).sampling is None


# ===========================================================================
# The built request, per wire (Inputs row 4)
# ===========================================================================

def _apply(model, route, params, values, provider=None):
    ctx = _ctx(model, values, provider=provider)
    built = sampling.apply_sampling(ctx, route, params)
    return built, ctx.sampling


def test_md_thinking_rule_per_wire():
    """Each provider's documented rule beside its thinking switch."""
    both = {"temperature": 0.4, "top_p": 0.97}
    # Anthropic: temperature never beside thinking; top-p only inside 0.95-1
    built, rec = _apply(HAIKU3, WIRE_ANTHROPIC, {"thinking": {"type": "adaptive"}}, both)
    assert "temperature" not in built and built["top_p"] == 0.97
    assert rec.held == {"temperature": sampling.HELD_THINKING}
    built, rec = _apply(HAIKU3, WIRE_ANTHROPIC, {"thinking": {"type": "enabled"}},
                        {"temperature": 0.4, "top_p": 0.5})
    assert "temperature" not in built and "top_p" not in built
    # negative: thinking off -> the temperature is sent (and only one of the two)
    built, rec = _apply(HAIKU3, WIRE_ANTHROPIC, {"thinking": {"type": "disabled"}}, both)
    assert built["temperature"] == 0.4 and "top_p" not in built
    assert rec.held == {"top_p": sampling.HELD_ONE_OF}
    built, _ = _apply(HAIKU3, WIRE_ANTHROPIC, {}, {"top_p": 0.5})
    assert built["top_p"] == 0.5
    # OpenAI Chat Completions and Responses: nothing beside a reasoning level
    built, rec = _apply(GPT4O, WIRE_CHAT, {"reasoning_effort": "low"}, both)
    assert "temperature" not in built and "top_p" not in built
    assert rec.held == {"temperature": sampling.HELD_THINKING, "top_p": sampling.HELD_THINKING}
    built, _ = _apply(GPT4O, WIRE_CHAT, {}, both)
    assert (built["temperature"], built["top_p"]) == (0.4, 0.97)
    built, _ = _apply(GPT4O, WIRE_RESPONSES, {"reasoning": {"effort": "low"}}, both)
    assert "temperature" not in built and "top_p" not in built
    built, _ = _apply(GPT4O, WIRE_RESPONSES, {"reasoning": None}, both)
    assert (built["temperature"], built["top_p"]) == (0.4, 0.97)
    # xAI: both sent beside reasoning, on either of its wires
    for route, switch in ((WIRE_CHAT, {"reasoning_effort": "high"}),
                          (WIRE_RESPONSES, {"reasoning": {"effort": "high"}})):
        built, rec = _apply(GROK, route, dict(switch), both)
        assert (built["temperature"], built["top_p"]) == (0.4, 0.97) and not rec.held
    # DeepSeek: thinking is on unless the request turns it off
    built, rec = _apply(DEEPSEEK, WIRE_CHAT, {}, both)
    assert "temperature" not in built and set(rec.held) == {"temperature", "top_p"}
    built, _ = _apply(DEEPSEEK, WIRE_CHAT, {"thinking": {"type": "disabled"}}, both)
    assert (built["temperature"], built["top_p"]) == (0.4, 0.97)
    built, _ = _apply(DEEPSEEK, WIRE_CHAT, {"thinking": {"type": "disabled"}}, {"top_p": 0})
    assert "top_p" not in built          # DeepSeek's top-p must be above 0
    # Gemini API and Vertex: both sent beside a thinking config
    from google.genai import types as genai_types
    config = genai_types.GenerateContentConfig(
        thinking_config=genai_types.ThinkingConfig(thinking_budget=128))
    built, rec = _apply(GEMINI, WIRE_GOOGLE, {"config": config}, both)
    assert (built["config"].temperature, built["config"].top_p) == (0.4, 0.97) and not rec.held
    body = {"generationConfig": {"thinkingConfig": {"thinkingBudget": 128}}}
    built, rec = _apply(GEMINI, WIRE_VERTEX, body, both, provider=Provider.VERTEX)
    assert built["generationConfig"]["temperature"] == 0.4
    assert built["generationConfig"]["topP"] == 0.97 and not rec.held


def test_md_wire_max_caps_a_floor_profile():
    """An unknown Claude-shaped id on the floor (max 2.0) is still capped by
    the Anthropic API's own range."""
    floor = dataclasses.replace(_cfg(UNKNOWN), provider=Provider.ANTHROPIC)
    ctx = dataclasses.replace(_ctx(UNKNOWN), model_config=floor,
                              sampling=sampling.sampling_for({"temperature": 1.8}, floor))
    assert sampling.apply_sampling(ctx, WIRE_ANTHROPIC, {})["temperature"] == 1.0


def test_md_applied_once():
    """A retry sends the same request: applying again changes nothing."""
    ctx = _ctx(GPT4O, {"temperature": 0.3, "top_p": 0.8})
    first = sampling.apply_sampling(ctx, WIRE_CHAT, {"model": GPT4O})
    snapshot = json.dumps(first, sort_keys=True)
    again = sampling.apply_sampling(ctx, WIRE_CHAT, first)
    assert json.dumps(again, sort_keys=True) == snapshot
    assert ctx.sampling.sent == {"temperature", "top_p"}


def test_md_retry_sends_the_same_values(monkeypatch):
    """Through stream_api_call: a passing failure and its retry carry the
    same values, once each."""
    seen = []

    async def bridge(context):
        seen.append(sampling.apply_sampling(context, WIRE_CHAT, {"model": GPT4O}))
        if len(seen) == 1:
            raise TurnError("server_error", "503", retriable=True, status=503)
        yield TextDelta(text="ok")

    monkeypatch.setattr(api_client, "_pick_bridge", lambda context: bridge)
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)
    events = _collect(api_client.stream_api_call(_ctx(GPT4O, {"temperature": 0.3})))
    assert TextDelta(text="ok") in events
    assert seen == [{"model": GPT4O, "temperature": 0.3}] * 2


def test_md_key_pool_same(tmp_path, monkeypatch):
    """A key-pool send: the key that is rested and the key that answers are
    sent the same values."""
    from server.engine_rebuild import key_pool_stream as kps
    from server.engine_rebuild.key_pool_state import KeyPoolState
    from server.key_pool_store import PoolMember, ResolvedPool

    members = tuple(PoolMember("m%d" % i, "Key %d" % i, "fixture-key-%d" % i, "")
                    for i in (1, 2))
    handle = kps.KeyPoolHandle(ResolvedPool("pool_md", "Work", "google", members),
                               KeyPoolState(str(tmp_path)))
    sent = []

    async def bridge(context):
        from server.engine_rebuild.google_stream import _build_request_params
        params = sampling.apply_sampling(context, WIRE_GOOGLE, _build_request_params(context))
        sent.append((context.api_key, params["config"].temperature, params["config"].top_p))
        if context.api_key == "fixture-key-1":
            raise TurnError("client_error", "429", retriable=True, status=429,
                            upstream_body=json.dumps({"error": {
                                "code": 429, "status": "RESOURCE_EXHAUSTED",
                                "message": "Resource has been exhausted (e.g. check quota)."}}))
        yield TextDelta(text="two")

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(api_client, "_pick_bridge", lambda context: bridge)
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)
    monkeypatch.setattr(kps, "_sleep", no_sleep)
    ctx = dataclasses.replace(_ctx(GEMINI, {"temperature": 0.6, "top_p": 0.9}),
                              api_key=handle.current().api_key, key_pool=handle)
    events = _collect(api_client.stream_api_call(ctx))
    assert TextDelta(text="two") in events
    assert [k for k, _t, _p in sent] == ["fixture-key-1", "fixture-key-2"]
    assert {(t, p) for _k, t, p in sent} == {(0.6, 0.9)}


def test_md_apply_never_breaks_the_send():
    """A request shape the writer does not expect is sent as built."""
    ctx = _ctx(GPT4O, {"temperature": 0.3})
    assert sampling.apply_sampling(ctx, WIRE_CHAT, None) is None
    assert sampling.apply_sampling(ctx, WIRE_GOOGLE, {"config": None}) == {"config": None}
    weird = {"generationConfig": "not-a-dict"}
    assert sampling.apply_sampling(ctx, WIRE_VERTEX, weird) is weird


# ===========================================================================
# Every one of the seven bridges, through its real streaming entry
# ===========================================================================

class _Stop(Exception):
    """Raised from the captured tap_wire: the request is built, nothing sent."""


def _drive(monkeypatch, module, fn_name, ctx):
    import importlib

    mod = importlib.import_module("server.engine_rebuild." + module)
    got = {}

    def tap(context, route, params):
        got["route"], got["params"] = route, params
        raise _Stop

    monkeypatch.setattr(mod, "tap_wire", tap)
    if hasattr(mod, "new_client"):
        monkeypatch.setattr(mod, "new_client", lambda *a, **k: SimpleNamespace(aio=SimpleNamespace()))

    async def run():
        async for _event in getattr(mod, fn_name)(ctx):
            pass

    with pytest.raises(_Stop):
        asyncio.run(run())
    params = got["params"]
    return json.loads(params) if isinstance(params, (bytes, str)) else params


_VALUES = {"temperature": 0.35, "top_p": 0.85}


@pytest.mark.parametrize("module,fn_name,model,provider,read", [
    ("anthropic_stream", "stream_anthropic", HAIKU3, None,
     lambda p: (p.get("temperature"), p.get("top_p"))),
    ("openai_stream", "stream_openai", GPT4O, None,
     lambda p: (p.get("temperature"), p.get("top_p"))),
    ("responses_stream", "stream_responses", "gpt-4.1", None,
     lambda p: (p.get("temperature"), p.get("top_p"))),
    ("google_stream", "stream_google", GEMINI, None,
     lambda p: (p["config"].temperature, p["config"].top_p)),
    ("vertex_stream", "stream_vertex", GEMINI, Provider.VERTEX,
     lambda p: (p["generationConfig"].get("temperature"), p["generationConfig"].get("topP"))),
    ("xai_stream", "stream_xai", GROK, None,
     lambda p: (p.get("temperature"), p.get("top_p"))),
])
def test_md_every_wire_carries(monkeypatch, module, fn_name, model, provider, read):
    """Each bridge's request carries the values where its API wants them --
    read at the bridge's own tap_wire, so the call sits before it."""
    ctx = _ctx(model, _VALUES, provider=provider)
    params = _drive(monkeypatch, module, fn_name, ctx)
    want = (0.35, None) if module == "anthropic_stream" else (0.35, 0.85)  # Anthropic: one of
    assert read(params) == want
    # negative: the same bridge with nothing set sends neither
    bare = _drive(monkeypatch, module, fn_name, _ctx(model, None, provider=provider))
    assert read(bare) == (None, None)


def test_md_every_wire_carries_deepseek(monkeypatch):
    """DeepSeek thinks unless the request turns it off, and its bridge never
    does: the values are held (and say so), and the hold is the bridge's."""
    ctx = _ctx(DEEPSEEK, _VALUES)
    params = _drive(monkeypatch, "deepseek_stream", "stream_deepseek", ctx)
    assert "temperature" not in params and "top_p" not in params
    assert set(ctx.sampling.held) == {"temperature", "top_p"}   # apply ran in the bridge


def test_md_every_bridge_has_one_call_before_its_tap():
    """The source pin behind the drive above: one apply_sampling per bridge,
    and it comes before that bridge's tap_wire (Vertex: inside the serializer)."""
    for name in ("anthropic", "openai", "responses", "google", "xai", "deepseek"):
        src = (ROOT / "server" / "engine_rebuild" / f"{name}_stream.py").read_text(encoding="utf-8")
        assert src.count("apply_sampling(") == 1, name
        assert src.index("apply_sampling(") < src.index("    tap_wire("), name
    vertex = (ROOT / "server" / "engine_rebuild" / "vertex_stream.py").read_text(encoding="utf-8")
    assert vertex.count("apply_sampling(") == 1
    start = vertex.index("def serialize_request_body")
    assert start < vertex.index("apply_sampling(") < vertex.index("def _normalize_part")


# ===========================================================================
# A provider that refuses the value anyway, and the notes (Inputs row 4)
# ===========================================================================

def _refusing_bridge(calls, body):
    async def bridge(context):
        built = sampling.apply_sampling(context, WIRE_CHAT, {"model": GPT4O})
        calls.append(built)
        if "temperature" in built:
            raise TurnError("bad_request", "400 from provider", retriable=False,
                            upstream_body=body, status=400)
        yield TextDelta(text="answered")
    return bridge


_REFUSED_BODY = json.dumps({"error": {
    "message": "Unsupported parameter: 'temperature' is not supported with this model.",
    "type": "invalid_request_error", "param": "temperature", "code": "unsupported_parameter"}})


def test_md_refused_note(monkeypatch):
    """The provider refuses the value anyway: sent again without it, one plain
    note, the turn completes; the model is remembered, and a later chat is
    told once that it was left out."""
    calls = []
    monkeypatch.setattr(api_client, "_pick_bridge", lambda c: _refusing_bridge(calls, _REFUSED_BODY))
    events = _collect(stream_turn(_ctx(GPT4O, {"temperature": 0.3}), api_client.stream_api_call))
    assert [c.get("temperature") for c in calls] == [0.3, None]
    done = [e for e in events if isinstance(e, TurnComplete)]
    assert done and done[0].result.response_text == "answered"
    assert not [e for e in events if isinstance(e, TurnError)]
    assert _notes(events) == [sampling.refused_text(frozenset({"temperature"}))]
    assert _notes(events)[0] == ("This model does not accept your temperature setting, so "
                                 "HyperRelay sent your message again without it and will leave "
                                 "it out for this model.")
    # the same chat: not sent, nothing said again
    calls.clear()
    events = _collect(stream_turn(_ctx(GPT4O, {"temperature": 0.3}), api_client.stream_api_call))
    assert [c.get("temperature") for c in calls] == [None] and _notes(events) == []
    # another chat: told once that it was left out
    other = _ctx(GPT4O, {"temperature": 0.3}, session="md-other")
    events = _collect(stream_turn(other, api_client.stream_api_call))
    assert _notes(events) == [sampling.held_text(sampling.HELD_REFUSED, frozenset({"temperature"}))]
    events = _collect(stream_turn(other, api_client.stream_api_call))
    assert _notes(events) == []


def test_md_refused_needs_the_name_and_the_send(monkeypatch):
    """Negatives: a 400 that names no sampling field, or names one that was
    not sent, stands as the error -- nothing is resent."""
    calls = []
    other_400 = json.dumps({"error": {"message": "max_tokens is too large", "param": "max_tokens"}})
    monkeypatch.setattr(api_client, "_pick_bridge", lambda c: _refusing_bridge(calls, other_400))
    events = _collect(api_client.stream_api_call(_ctx(GPT4O, {"temperature": 0.3})))
    assert len(calls) == 1 and [e for e in events if isinstance(e, TurnError)]
    calls.clear()

    async def names_it_unsent(context):
        calls.append(sampling.apply_sampling(context, WIRE_CHAT, {"reasoning_effort": "low"}))
        raise TurnError("bad_request", "400", retriable=False, upstream_body=_REFUSED_BODY, status=400)
        yield  # pragma: no cover

    monkeypatch.setattr(api_client, "_pick_bridge", lambda c: names_it_unsent)
    events = _collect(api_client.stream_api_call(_ctx(GPT4O, {"temperature": 0.3})))
    assert len(calls) == 1 and [e for e in events if isinstance(e, TurnError)]


def test_md_refused_after_output_is_not_resent(monkeypatch):
    calls = []

    async def speaks_then_fails(context):
        calls.append(sampling.apply_sampling(context, WIRE_CHAT, {}))
        yield TextDelta(text="half")
        raise TurnError("bad_request", "400", retriable=False, upstream_body=_REFUSED_BODY, status=400)

    monkeypatch.setattr(api_client, "_pick_bridge", lambda c: speaks_then_fails)
    events = _collect(api_client.stream_api_call(_ctx(GPT4O, {"temperature": 0.3})))
    assert len(calls) == 1 and isinstance(events[-1], TurnError)


def test_md_refused_both_one_at_a_time(monkeypatch):
    """Both values sent, refused one by one: each resend drops only what was
    named, and the turn still completes."""
    calls = []

    async def refuses_each(context):
        built = sampling.apply_sampling(context, WIRE_CHAT, {})
        calls.append(built)
        for name in ("temperature", "top_p"):
            if name in built:
                body = json.dumps({"error": {"message": f"Unsupported parameter: '{name}'",
                                             "param": name}})
                raise TurnError("bad_request", "400", retriable=False, upstream_body=body, status=400)
        yield TextDelta(text="ok")

    monkeypatch.setattr(api_client, "_pick_bridge", lambda c: refuses_each)
    events = _collect(api_client.stream_api_call(_ctx(GPT4O, {"temperature": 0.3, "top_p": 0.5})))
    assert calls == [{"temperature": 0.3, "top_p": 0.5}, {"top_p": 0.5}, {}]
    assert TextDelta(text="ok") in events
    assert len(_notes(events)) == 2 and "top-p" in _notes(events)[1]


class _Sdk400(Exception):
    """What the Anthropic SDK raises for a 400: the parsed body on ``.body``."""

    def __init__(self, message):
        super().__init__("Error code: 400")
        self.body = {"type": "error", "error": {"type": "invalid_request_error",
                                                "message": message}}


def test_md_anthropic_self_heal_leaves_sampling_to_sampling():
    """fix 1: the Anthropic self-heal never drops or remembers the person's
    temperature -- it raises the 400 unchanged, so sampling keeps the one
    record and does the resend (test_md_fix1_one_memory_next_turn)."""
    ctx = _ctx(HAIKU3, {"temperature": 0.3})
    params = sampling.apply_sampling(ctx, WIRE_ANTHROPIC, {"model": HAIKU3, "messages": []})
    sent = []

    async def attempt(p):
        sent.append(dict(p))
        if "temperature" in p:
            raise TurnError("bad_request", "400", retriable=False) from _Sdk400(
                "temperature: not supported for this model")
        yield TextDelta(text="ok")

    with pytest.raises(TurnError):
        _collect(run_with_self_heal(provider=ANTHROPIC, model=HAIKU3, params=params,
                                    attempt=attempt, named_field=anthropic_named_field))
    assert [p.get("temperature") for p in sent] == [0.3]
    # negative: another named setting is still the self-heal's own
    sent.clear()

    async def other(p):
        sent.append(dict(p))
        if "service_tier" in p:
            raise TurnError("bad_request", "400", retriable=False) from _Sdk400(
                "service_tier: not supported for this model")
        yield TextDelta(text="ok")

    events = _collect(run_with_self_heal(
        provider=ANTHROPIC, model=HAIKU3, params={**params, "service_tier": "auto"},
        attempt=other, named_field=anthropic_named_field))
    assert len(sent) == 2 and TextDelta(text="ok") in events


# ===========================================================================
# Fix round 1 (plan "Fix round 1 (part d)", its Inputs table)
# ===========================================================================

def _claude_refuses(monkeypatch, sent, field="temperature",
                    message="temperature: this model does not accept a non-default value"):
    """The real Anthropic bridge (self-heal included), its one send faked: a
    400 in the SDK's own shape whenever *field* is on the wire."""
    from server.engine_rebuild import anthropic_stream

    async def attempt(_client, _context, params, _markers):
        sent.append({k: params.get(k) for k in ("temperature", "top_p")})
        if field in params:
            raise TurnError("bad_request", "Error code: 400", retriable=False) from _Sdk400(message)
        yield TextDelta(text="ok")

    monkeypatch.setattr(anthropic_stream, "_stream_attempt", attempt)


def _turn(ctx):
    return _collect(stream_turn(ctx, api_client.stream_api_call))


_BOTH = {"temperature": 0.3, "top_p": 0.9}


def test_md_fix1_one_memory_next_turn(monkeypatch):
    """Both values set, a Claude model that refuses temperature, thinking off:
    turn 1 is resent with top-p (the refused temperature no longer holds it
    back), and turn 2 sends top-p, not temperature -- the self-heal and
    sampling read one record."""
    sent = []
    _claude_refuses(monkeypatch, sent)
    events = _turn(_ctx(HAIKU3, _BOTH))
    assert sent == [{"temperature": 0.3, "top_p": None}, {"temperature": None, "top_p": 0.9}]
    assert [e for e in events if isinstance(e, TurnComplete)]
    assert sampling._refused_for(Provider.ANTHROPIC, HAIKU3) == frozenset({"temperature"})
    sent.clear()
    events = _turn(_ctx(HAIKU3, _BOTH))
    assert sent == [{"temperature": None, "top_p": 0.9}]
    assert [e for e in events if isinstance(e, TurnComplete)]
    # negative: a model nothing was learned for still sends its temperature
    sent.clear()
    _turn(_ctx("claude-3-opus", _BOTH))
    assert sent[0] == {"temperature": 0.3, "top_p": None}


def test_md_fix1_one_note(monkeypatch):
    """One note, never two that contradict: the refusal is said once in the
    turn it happened, nothing again in that chat, once in another chat --
    never "sent your temperature" beside "refused your temperature"."""
    sent = []
    _claude_refuses(monkeypatch, sent)
    turns = [_notes(_turn(_ctx(HAIKU3, _BOTH))), _notes(_turn(_ctx(HAIKU3, _BOTH))),
             _notes(_turn(_ctx(HAIKU3, _BOTH, session="md-other"))),
             _notes(_turn(_ctx(HAIKU3, _BOTH, session="md-other")))]
    assert turns == [[sampling.refused_text(frozenset({"temperature"}))], [],
                     [sampling.held_text(sampling.HELD_REFUSED, frozenset({"temperature"}))], []]
    every = [n for notes in turns for n in notes]
    assert sampling.held_text(sampling.HELD_ONE_OF, frozenset({"top_p"})) not in every
    assert not [n for n in every if "refused one of" in n or "a setting earlier" in n]


@pytest.mark.parametrize("cause,body", [
    # OpenAI: a tool's JSON schema has a "temperature" property
    (None, json.dumps({"error": {
        "message": "Invalid schema for function 'get_weather': In context=('properties', "
                   "'temperature'), 'minimum' is not permitted.",
        "type": "invalid_request_error", "param": "tools[0].function.parameters",
        "code": "invalid_function_parameters"}})),
    # Anthropic: the path leads with the tool, the word sits inside it
    ("tools.0.custom.input_schema: property 'temperature' must declare a type", None),
    # Gemini / Vertex: the word in a function declaration's path
    (None, json.dumps({"error": {"code": 400, "status": "INVALID_ARGUMENT",
        "message": "* GenerateContentRequest.tools[0].function_declarations[0].parameters"
                   ".properties[temperature].type: must be specified"}})),
    # prose that merely quotes the word
    (None, json.dumps({"error": {"message": "Your prompt mentions temperature and top_p "
                                            "too many times", "param": None}})),
])
def test_md_fix1_schema_word_not_refusal(monkeypatch, cause, body):
    """A 400 that only quotes the word (a tool schema, prose) is not a
    refusal of OUR field: no resend, nothing learned, the error stands."""
    calls = []

    async def bridge(context):
        calls.append(sampling.apply_sampling(context, WIRE_CHAT, {"model": GPT4O}))
        err = TurnError("bad_request", "400 from provider", retriable=False,
                        upstream_body=body, status=400)
        if cause:
            raise err from _Sdk400(cause)
        raise err
        yield  # pragma: no cover

    monkeypatch.setattr(api_client, "_pick_bridge", lambda c: bridge)
    events = _collect(api_client.stream_api_call(_ctx(GPT4O, _BOTH)))
    assert len(calls) == 1 and [e for e in events if isinstance(e, TurnError)]
    assert _notes(events) == []
    assert sampling._refused_for(Provider.OPENAI, GPT4O) == frozenset()


@pytest.mark.parametrize("cause,body", [
    (None, _REFUSED_BODY),                                               # error.param
    ("temperature: this model does not accept a non-default value", None),  # Anthropic lead
    ("`temperature` and `top_p` cannot both be specified for this model.", None),  # quoted lead
    (None, json.dumps({"error": {"message": "Unsupported parameter: 'temperature' is not "
                                            "supported with this model.", "param": None}})),
    (None, json.dumps({"error": {"code": 400, "status": "INVALID_ARGUMENT", "details": [
        {"fieldViolations": [{"field": "generation_config.temperature",
                              "description": "not supported"}]}]}})),     # Google path
])
def test_md_fix1_field_path_is_refusal(monkeypatch, cause, body):
    """The positive half: each provider's own way of naming the field."""
    calls = []

    async def bridge(context):
        built = sampling.apply_sampling(context, WIRE_CHAT, {"model": GPT4O})
        calls.append(built)
        if "temperature" in built:
            err = TurnError("bad_request", "400", retriable=False, upstream_body=body, status=400)
            if cause:
                raise err from _Sdk400(cause)
            raise err
        yield TextDelta(text="ok")

    monkeypatch.setattr(api_client, "_pick_bridge", lambda c: bridge)
    events = _collect(api_client.stream_api_call(_ctx(GPT4O, {"temperature": 0.3})))
    assert [c.get("temperature") for c in calls] == [0.3, None]
    assert TextDelta(text="ok") in events


def test_md_fix1_named_fields_limits():
    """Fail closed at every limit: a body too big to parse, a cause chain
    deeper than the reader goes, a cause that points at itself -- nothing is
    named, so nothing is resent or learned. The spellings each provider uses
    are ours; a deeper path or another case is not."""
    named = sampling.named_fields
    pad = "x" * (8 * sampling._BODY_CAP + 1)
    huge = json.dumps({"error": {"param": "temperature", "message": pad}})
    assert named(TurnError("bad_request", "400", upstream_body=huge, status=400)) == frozenset()
    assert named(TurnError("bad_request", "400", upstream_body=_REFUSED_BODY)) == {"temperature"}
    deep = TurnError("bad_request", "400")
    node = deep
    for _ in range(sampling._CAUSES):
        nxt = TurnError("bad_request", "400")
        node.__cause__ = nxt
        node = nxt
    node.__cause__ = _Sdk400("temperature: refused")
    assert named(deep) == frozenset()
    loop = TurnError("bad_request", "400")
    loop.__cause__ = loop
    assert named(loop) == frozenset()
    for path, want in (("temperature", "temperature"), ("top_p", "top_p"), ("topP", None),
                       ("generationConfig.topP", "top_p"), ("generation_config.top_p", "top_p"),
                       ("tools.0.temperature", None), ("TEMPERATURE", None), ("top-p", None),
                       ("", None), (None, None), (7, None)):
        assert sampling._field(path) == want, path


def test_md_fix1_learn_after_resend(monkeypatch):
    """Learned only after the resend without the field gets through: a resend
    that fails the same way learns nothing, says nothing untrue, and the next
    turn sends the value again."""
    calls = []

    async def always_400(context):
        calls.append(sampling.apply_sampling(context, WIRE_CHAT, {"model": GPT4O}))
        raise TurnError("bad_request", "400", retriable=False, upstream_body=_REFUSED_BODY,
                        status=400)
        yield  # pragma: no cover

    monkeypatch.setattr(api_client, "_pick_bridge", lambda c: always_400)
    events = _collect(api_client.stream_api_call(_ctx(GPT4O, {"temperature": 0.3})))
    assert [c.get("temperature") for c in calls] == [0.3, None]
    assert [e for e in events if isinstance(e, TurnError)]
    assert sampling._refused_for(Provider.OPENAI, GPT4O) == frozenset()
    assert sampling.refused_text(frozenset({"temperature"})) not in _notes(events)
    calls.clear()
    _collect(api_client.stream_api_call(_ctx(GPT4O, {"temperature": 0.3})))
    assert calls[0].get("temperature") == 0.3
    # negative: a resend that gets through is what teaches it
    calls.clear()
    monkeypatch.setattr(api_client, "_pick_bridge", lambda c: _refusing_bridge(calls, _REFUSED_BODY))
    _collect(api_client.stream_api_call(_ctx(GPT4O, {"temperature": 0.3})))
    assert sampling._refused_for(Provider.OPENAI, GPT4O) == frozenset({"temperature"})


_REFUSING_ROWS = ("claude-fable-5", "claude-fable-5-1", "claude-fable-5-2", "claude-opus-4-7",
                  "claude-opus-4-8", "claude-opus-5", "claude-opus-5-5", "claude-sonnet-5",
                  "claude-sonnet-5-5", "claude-haiku-5-5")


def test_md_fix1_profile_refuses_claude(monkeypatch):
    """The Claude rows the provider's page names as refusing non-default
    sampling (read 2026-12-01) say so: never sent, no wasted first request.
    Older rows the page settles as taking it keep it."""
    from server.engine_rebuild.capabilities import resolve
    for model in _REFUSING_ROWS:
        p = resolve(model, {"provider": "anthropic", "model": model, "api_key": "k"})
        assert p.temperature_supported is False, model
        cfg = _cfg(model)
        assert cfg.temperature_max is None, model
        assert sampling.sampling_for(_BOTH, cfg) is None, model
    params = _drive(monkeypatch, "anthropic_stream", "stream_anthropic", _ctx("claude-opus-5-5", _BOTH))
    assert "temperature" not in params and "top_p" not in params
    for model in ("claude-3-haiku", "claude-sonnet-4-6", "claude-opus-4-6", "claude-haiku-4-5"):
        assert _cfg(model).temperature_max == 1.0, model
    # deepseek-chat: the old non-thinking name (DeepSeek change log, read 2026-12-01)
    assert resolve("deepseek-chat", {"provider": "deepseek", "model": "deepseek-chat",
                                     "api_key": "k"}).thinking_supported is False


def test_md_fix1_words_true():
    """Settings no longer says the two knobs are coming soon, and the in-IDE
    help says what is sent now."""
    import re
    src = (ROOT / "js" / "components" / "settings" / "roster-knobs.js").read_text(encoding="utf-8")
    for knob in ("temperature", "top_p"):
        block = re.search(r"\{\s*id: '%s',(.*?)\n    \}" % knob, src, re.S).group(1)
        assert "parked" not in block, knob
    assert re.search(r"\{\s*id: 'seed',(.*?)\n    \}", src, re.S).group(1).count("parked: true") == 1
    skill = (ROOT / "skills" / "hyperrelay-tutorial" / "SKILL-rebuild.md").read_text(encoding="utf-8")
    more = skill[skill.index("### More options"):]
    more = more[:more.index("\n### ", 5)]
    assert "Temperature" in more and "Top-p" in more and "sent" in more
    assert "Each says **Coming soon**: HyperRelay does not use them yet" not in more
    assert "Temperature, Top-p, Context window" not in more
    pin = skill[skill.index("**Extended thinking pins"):]
    pin = pin[:pin.index("\n\n")]
    assert "does not send" in pin and "Top-p" in pin


def test_md_fix1_zero_and_level_notes(monkeypatch):
    """Nits: DeepSeek's top-p of 0 is held WITH its note; a reasoning level of
    "none" is not called thinking."""
    built, rec = _apply(DEEPSEEK, WIRE_CHAT, {"thinking": {"type": "disabled"}}, {"top_p": 0})
    assert "top_p" not in built and rec.held == {"top_p": sampling.HELD_ZERO}
    assert sampling.held_text(sampling.HELD_ZERO, frozenset({"top_p"})) == (
        "This model does not take a top-p setting of 0, so HyperRelay sent your message "
        "without it.")
    built, rec = _apply(GPT4O, WIRE_CHAT, {"reasoning_effort": "none"}, {"temperature": 0.4})
    assert "temperature" not in built and rec.held == {"temperature": sampling.HELD_LEVEL}
    assert "thinks" not in sampling.held_text(sampling.HELD_LEVEL, frozenset({"temperature"}))
    built, rec = _apply(GPT4O, WIRE_RESPONSES, {"reasoning": {"effort": "none"}}, {"temperature": 0.4})
    assert rec.held == {"temperature": sampling.HELD_LEVEL}
    # negative: a real level is thinking
    _b, rec = _apply(GPT4O, WIRE_CHAT, {"reasoning_effort": "low"}, {"temperature": 0.4})
    assert rec.held == {"temperature": sampling.HELD_THINKING}


def test_md_fix1_write_records_each_field_and_warns(monkeypatch, caplog):
    """Nit: a write that fails part-way records what it wrote, and a dropped
    explicit setting is logged at warning, never debug."""
    import logging

    class _Half:
        def __setattr__(self, name, value):
            if name == "top_p":
                raise ValueError("no top_p here")
            object.__setattr__(self, name, value)

    ctx = _ctx(GEMINI, _BOTH)
    with caplog.at_level(logging.WARNING, logger="server.engine_rebuild.sampling"):
        sampling.apply_sampling(ctx, WIRE_GOOGLE, {"config": _Half()})
    assert ctx.sampling.sent == {"temperature"}
    assert [r for r in caplog.records if r.levelno == logging.WARNING and "top_p" in r.getMessage()]


def test_md_held_note_once_per_chat(monkeypatch):
    """A value held back beside thinking is said once per chat, in plain words."""
    async def reasoning(context):
        sampling.apply_sampling(context, WIRE_CHAT, {"reasoning_effort": "high"})
        yield TextDelta(text="ok")

    monkeypatch.setattr(api_client, "_pick_bridge", lambda c: reasoning)
    first = _collect(api_client.stream_api_call(_ctx(GPT4O, {"temperature": 0.3})))
    assert _notes(first) == [("This model does not use your temperature setting while it "
                              "thinks, so HyperRelay sent your message without it.")]
    assert _collect(api_client.stream_api_call(_ctx(GPT4O, {"temperature": 0.3}))) == [
        TextDelta(text="ok")]
    other = _notes(_collect(api_client.stream_api_call(
        _ctx(GPT4O, {"temperature": 0.3}, session="md-2"))))
    assert len(other) == 1
    # negative: nothing set, nothing said
    assert _notes(_collect(api_client.stream_api_call(_ctx(GPT4O, None, session="md-3")))) == []


@pytest.mark.parametrize("fields,label", [
    ({"temperature"}, "your temperature setting"),
    ({"top_p"}, "your top-p setting"),
    ({"temperature", "top_p"}, "your temperature and top-p settings"),
])
def test_md_note_words(fields, label):
    text = sampling.refused_text(frozenset(fields))
    assert label in text
    assert ("them" in text) is (len(fields) == 2)
    for reason in (sampling.HELD_THINKING, sampling.HELD_REFUSED):
        assert label in sampling.held_text(reason, frozenset(fields))
    for word in ("top_p", "temperature_max", "param", "400"):
        assert word not in text


# ===========================================================================
# The rules are data, dated, and the snapshot carries the same rows
# ===========================================================================

def test_md_rules_are_dated_data_for_seven_wires():
    assert set(sampling.RULES) == {"anthropic", "chat", "responses", "google", "vertex",
                                   "xai", "deepseek"}
    for key, rule in sampling.RULES.items():
        assert rule.read == "2026-12-01", key
        assert rule.doc.startswith("https://"), key
    assert sampling.rule_for(WIRE_CHAT, Provider.XAI) is sampling.RULES["xai"]
    assert sampling.rule_for(WIRE_RESPONSES, Provider.XAI) is sampling.RULES["xai"]
    assert sampling.rule_for(WIRE_CHAT, Provider.DEEPSEEK) is sampling.RULES["deepseek"]
    assert sampling.rule_for(WIRE_CHAT, Provider.OPENAI_COMPAT) is sampling.RULES["chat"]
    assert sampling.rule_for(WIRE_VERTEX, Provider.VERTEX) is sampling.RULES["vertex"]
    assert sampling.rule_for("no-such-wire", Provider.OPENAI) is None


def test_md_snapshot_carries_every_rule_row():
    snap = (ROOT / "docs" / "Master-Project-Guide" / "rebuild" / "integrations"
            / "provider-capability-snapshot.md").read_text(encoding="utf-8")
    section = snap[snap.index("## Sampling (temperature and top-p)"):]
    for key, rule in sampling.RULES.items():
        assert f"| `{key}` |" in section, key
        assert rule.doc in section, key
    assert "2026-12-01" in section


def test_md_no_model_name_list():
    """Capability-driven only: the module names no model."""
    src = (ROOT / "server" / "engine_rebuild" / "sampling.py").read_text(encoding="utf-8")
    for word in ("claude-", "gpt-", "gemini-", "grok-", "deepseek-", "o1", "o3"):
        assert f'"{word}' not in src and f"'{word}" not in src, word
