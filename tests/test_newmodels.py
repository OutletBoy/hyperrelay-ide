"""newmodels -- a new model works on day one, every tool included.

Plan: docs/PLANS/ide-product/2026-11-14-newmodels-a-new-model-works-on-day-one.md
(the LA 2026-11-14 17:25, replacing the modelsense-floor ruling). A model with
no manifest row of its own is ASSUMED to do what the model it continues does
(family.py), gets its route's facts (route_facts.json), and a setting the
provider refuses is LEARNED once (capabilities/learned.py,
provider_field_retry.py). Every test isolates the runtime folder, so no
machine's cached model list or learned file leaks in.
"""
from __future__ import annotations

import asyncio
import copy
import dataclasses
import hashlib
import json
import logging
import re
import threading
import time

import anthropic
import httpx
import pytest

from server.engine_rebuild import provider_field_retry as field_retry
from server.engine_rebuild.capabilities import learned, resolver
from server.engine_rebuild.capabilities.floor import floor_layer
from server.engine_rebuild.capabilities.manifest import (
    Manifest, load_manifest, normalize_model_id,
)
from server.engine_rebuild.capabilities.profile import Layer
from server.engine_rebuild.capabilities.resolver import load_route_facts, resolve
from server.engine_rebuild.model_router import Provider, detect_provider
from server.engine_rebuild.stream_events import ModelNotice, TextDelta, TurnError

SONNET_6 = "claude-sonnet-6"
VERTEX_CLAUDE = "publishers/anthropic/models/"
VERTEX_GEMINI = "publishers/google/models/"
_PER_MODEL = ("context_window", "max_output_tokens", "thinking_supported",
              "thinking_adaptive", "effort_supported", "vision", "tool_calling")


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    """An empty runtime folder for every test; fresh warn-once and self-heal
    memory, so each test sees only what it made."""
    from server.engine_rebuild import cache_header_latch, request_self_heal
    relay = tmp_path / "relay"
    relay.mkdir()
    monkeypatch.setenv("HYPERRELAY_RELAY_DIR", str(relay))
    resolver.reset_prefix_inheritance_warned()
    request_self_heal.reset_self_heal_memory()
    cache_header_latch.reset_header_latch()
    learned._READ_CACHE.clear()
    yield relay
    request_self_heal.reset_self_heal_memory()
    cache_header_latch.reset_header_latch()


def _resolve(model_id, record=None):
    rec = record if record is not None else {"provider": detect_provider(model_id).value,
                                             "model": model_id}
    return resolve(model_id, rec)


def _axes(p, names=_PER_MODEL):
    return {a: getattr(p, a) for a in names}


# ===========================================================================
# N1 -- successor inheritance
# ===========================================================================

def test_newer_sibling_assumed():
    """P1: the newer sibling had the floor on every axis; now it has its line's."""
    p = _resolve(SONNET_6)
    row = _resolve("claude-sonnet-5-5")
    assert p.tool_calling and p.native_search
    assert p.max_output_tokens == row.max_output_tokens == 128_000
    assert p.thinking_supported and p.effort_supported and p.vision
    assert p.provenance["max_output_tokens"] is Layer.ASSUMED
    assert p.provenance["thinking_supported"] is Layer.ASSUMED


def test_older_release_keeps_floor():
    """Edge 1: an older unknown release is never credited with a later one's."""
    p = _resolve("claude-opus-4-9")
    floor = floor_layer()
    assert Layer.ASSUMED not in p.provenance.values()
    assert p.max_output_tokens == floor["max_output_tokens"]
    # reasonday-a: its reasoning is the PROVIDER's knob (ROUTE), never the
    # later row's (a refusal is learned and narrows it)
    assert p.thinking_supported is True and p.effort_supported is True
    assert p.provenance["thinking_supported"] is Layer.ROUTE
    assert p.provenance["max_output_tokens"] is Layer.FLOOR
    # the route's fact still holds: every Claude model takes tools
    assert p.tool_calling is True and p.provenance["tool_calling"] is Layer.ROUTE


def test_new_name_gets_route_only():
    p = _resolve("claude-newfamily-1")
    assert Layer.ASSUMED not in p.provenance.values()
    assert p.tool_calling and p.provenance["tool_calling"] is Layer.ROUTE
    assert p.native_search and p.provenance["native_search"] is Layer.ROUTE
    assert p.max_output_tokens == floor_layer()["max_output_tokens"]
    # reasonday-a: the route's reasoning knob, too
    assert p.thinking_supported and p.provenance["thinking_supported"] is Layer.ROUTE


def test_a_variant_of_a_known_model_is_assumed_from_it():
    p = _resolve("gpt-5-nano")
    assert p.provenance["max_output_tokens"] is Layer.ASSUMED
    assert p.max_output_tokens == _resolve("gpt-5").max_output_tokens
    # an unversioned catch-all row is no evidence: a new name
    q = _resolve("grok-beta")
    assert Layer.ASSUMED not in q.provenance.values()


def test_empty_id_floor():
    for mid in ("", "   ", None, 7):
        p = resolve(mid, {})
        assert p.tool_calling is False and p.max_output_tokens == 4_096
        assert Layer.ASSUMED not in p.provenance.values()


def test_huge_id_resolves():
    for mid in ("claude-sonnet-" + "x" * 4096, "claude-sonnet-" + "6-" * 2048,
                "gpt-" + "9" * 4096):
        p = _resolve(mid)
        assert p.model_id == mid


def test_snapshot_of_new_model_assumed():
    base = _axes(_resolve(SONNET_6))
    for mid in (SONNET_6 + "-20270101", SONNET_6 + "-2027-01-01", SONNET_6 + "@20270101"):
        assert _axes(_resolve(mid)) == base, mid


def test_dotted_and_dashed_one_answer():
    a = _axes(_resolve("claude-sonnet-6.5"))
    assert a == _axes(_resolve("claude-sonnet-6-5")) == _axes(_resolve(" CLAUDE-SONNET-6-5 "))
    assert a["max_output_tokens"] == 128_000


def test_vertex_path_id_assumed():
    p = _resolve(VERTEX_CLAUDE + SONNET_6)
    assert p.routing_provider == "vertex" and p.capability_family == "anthropic"
    assert _axes(p) == _axes(_resolve(SONNET_6))
    assert p.provenance["max_output_tokens"] is Layer.ASSUMED
    # edge 4: no Claude search handler on Vertex -- the delegate, never a 400
    assert p.native_search is False
    g = _resolve(VERTEX_GEMINI + "gemini-4-pro")
    assert g.routing_provider == "vertex" and g.tool_calling and g.native_search
    assert g.provenance["thinking_supported"] is Layer.ASSUMED
    # a Vertex "@" snapshot of a rowed Claude is that row, not a neighbour's
    s = _resolve(VERTEX_CLAUDE + "claude-sonnet-4-5@20250929")
    assert s.max_output_tokens == _resolve("claude-sonnet-4-5").max_output_tokens
    assert s.provenance["max_output_tokens"] is Layer.MANIFEST


def test_env_and_record_id_same():
    """The wire's record-less view and the agent record's view agree."""
    from server.engine_rebuild.model_router import get_model_config
    cfg = get_model_config(SONNET_6)
    p = resolve(SONNET_6, {"provider": "anthropic", "model": SONNET_6})
    assert (cfg.max_output_tokens, cfg.supports_thinking, cfg.supports_web_search) == (
        p.max_output_tokens, p.thinking_supported, p.native_search)
    assert cfg.max_output_known is True


def test_user_no_thinking_beats_assumed():
    """Edge 5: USER outranks ASSUMED (the merge order is unchanged)."""
    p = resolve(SONNET_6, {"provider": "anthropic", "model": SONNET_6,
                           "capability_overrides": {"thinking_supported": False,
                                                    "native_search": False}})
    assert p.thinking_supported is False and p.provenance["thinking_supported"] is Layer.USER
    assert p.native_search is False and p.provenance["native_search"] is Layer.USER


def test_local_model_unchanged():
    """Edge 8: a local model has no route facts; its own probe (LIVE) decides."""
    p = resolve("llama3.1:8b", {"provider": "ollama", "model": "llama3.1:8b"})
    assert p.routing_provider == "unknown"
    assert p.tool_calling is False and p.provenance["tool_calling"] is Layer.FLOOR
    # a local model named like a cloud one, or like a cloud successor, is the
    # local server's: no cloud row assumed, no cloud route facts
    for mid in ("gpt-oss:20b", "gpt-6", SONNET_6):
        for local in ("ollama", "lmstudio", "openai_compat"):
            q = resolve(mid, {"provider": local, "model": mid})
            assert Layer.ASSUMED not in q.provenance.values(), (mid, local)
            assert Layer.ROUTE not in q.provenance.values(), (mid, local)
    from server.routes.stream_request_parser import KEYLESS_PROVIDERS
    assert resolver._LOCAL_PROVIDERS == KEYLESS_PROVIDERS


def test_deepseek_reasoner_row_beats_route():
    """Edge 9: the reasoner's own row says no tools; MANIFEST outranks ROUTE."""
    p = _resolve("deepseek-reasoner")
    assert p.tool_calling is False and p.provenance["tool_calling"] is Layer.MANIFEST
    q = _resolve("deepseek-v9-chat")
    assert q.tool_calling is True and q.provenance["tool_calling"] is Layer.ROUTE


def test_log_names_the_row(caplog):
    caplog.set_level(logging.WARNING)
    _resolve(SONNET_6)
    _resolve(SONNET_6)
    lines = [r.getMessage() for r in caplog.records if "assumed from" in r.getMessage()]
    assert len(lines) == 1
    assert "'claude-sonnet-5-5'" in lines[0] and SONNET_6 in lines[0]
    assert "safe floor" not in lines[0]
    caplog.clear()
    _resolve("claude-opus-4-9")
    [older] = [r.getMessage() for r in caplog.records if "claude-opus-4-9" in r.getMessage()]
    assert "safe floor" in older and "assumed from" not in older


def test_haiku_5_5_row():
    p = _resolve("claude-haiku-5-5")
    assert (p.context_window, p.max_output_tokens) == (1_000_000, 128_000)
    assert p.thinking_supported and p.thinking_adaptive and p.effort_supported
    assert p.provenance["max_output_tokens"] is Layer.MANIFEST
    # search is the route's (N2), correctable by the provider (N3)
    assert p.native_search and p.provenance["native_search"] is Layer.ROUTE


# ===========================================================================
# N2 -- route facts
# ===========================================================================

def test_every_routing_provider_has_a_route_row():
    table = load_route_facts()
    for member in Provider:
        if member is Provider.VERTEX:
            assert {"vertex:google", "vertex:anthropic"} <= set(table)
        else:
            assert member.value in table, member
    for mid in ("claude-x", "gpt-x", "gemini-x", "grok-x", "deepseek-x",
                VERTEX_CLAUDE + "claude-x", VERTEX_GEMINI + "gemini-x", "llama"):
        routing, _ = resolver.route_and_id(mid)
        assert routing in table or f"{routing}:google" in table, mid


def test_route_facts_hold_only_route_axes():
    """Never limits: those are per model. Tools, search, and (reasonday-a) the
    provider's reasoning knob."""
    for facts in load_route_facts().values():
        assert set(facts) <= {"tool_calling", "native_search", *resolver.REASONING_AXES}


def _with_route_facts(monkeypatch, table):
    monkeypatch.setattr(resolver, "_cached_route_facts", lambda: table)


def test_route_facts_missing_floor(tmp_path, caplog, monkeypatch):
    caplog.set_level(logging.WARNING)
    missing = tmp_path / "nope.json"
    table = load_route_facts(missing)
    assert table == {}
    warned = [r.getMessage() for r in caplog.records if "route facts" in r.getMessage()]
    assert len(warned) == 1 and str(missing) in warned[0] and "safe floor" in warned[0]
    _with_route_facts(monkeypatch, table)
    assert _resolve("claude-newfamily-1").tool_calling is False


def test_route_facts_corrupt_floor(tmp_path, caplog):
    caplog.set_level(logging.WARNING)
    for text in ("{not json", '{"routes": []}', "[]", '{"version": 1}'):
        path = tmp_path / "rf.json"
        path.write_text(text, encoding="utf-8")
        assert load_route_facts(path) == {}, text
    assert len([r for r in caplog.records if "route facts" in r.getMessage()]) == 4


def test_route_facts_empty(tmp_path, monkeypatch):
    path = tmp_path / "rf.json"
    path.write_text('{"routes": {}}', encoding="utf-8")
    table = load_route_facts(path)
    assert table == {}
    _with_route_facts(monkeypatch, table)
    p = _resolve("claude-newfamily-1")
    assert p.tool_calling is False and p.native_search is False


def test_route_facts_unknown_provider(tmp_path, monkeypatch):
    path = tmp_path / "rf.json"
    path.write_text(json.dumps({"routes": {
        "martian": {"tool_calling": True},
        "anthropic": {"tool_calling": True, "max_output_tokens": 999_999,
                      "native_search": "maybe", "thinking_supported": True},
        "openai": {"tool_calling": 1},
    }}), encoding="utf-8")
    table = load_route_facts(path)
    assert table["anthropic"] == {"tool_calling": True,       # per-model axes dropped
                                  "thinking_supported": True}  # the knob kept (reasonday-a)
    assert table["openai"] == {}                            # 1 is not a boolean
    _with_route_facts(monkeypatch, table)
    assert _resolve("mystery-model-x").tool_calling is False
    p = _resolve("claude-newfamily-1")
    assert p.max_output_tokens == 4_096 and p.native_search is False


# ===========================================================================
# N3 -- learned denials (the file)
# ===========================================================================

def test_no_learned_file(_isolated):
    assert not (_isolated / learned.FILENAME).exists()
    assert learned.learned_layer("anthropic", SONNET_6) == {}
    assert _resolve(SONNET_6).thinking_supported is True


def test_learned_corrupt_empty(_isolated):
    path = _isolated / learned.FILENAME
    for text in ("{torn", "[]", '{"models": []}', '{"models": {"anthropic:claude-sonnet-6": 5}}',
                 '{"models": {"anthropic:claude-sonnet-6": {"deny": {"vision": false, '
                 '"thinking_supported": true, "max_output_tokens": -3}}}}'):
        path.write_text(text, encoding="utf-8")
        learned._READ_CACHE.clear()
        assert learned.learned_layer("anthropic", SONNET_6) == {}, text
        assert _resolve(SONNET_6).thinking_supported is True
    path.write_text("{torn", encoding="utf-8")
    assert learned.record_denial("anthropic", SONNET_6, {"thinking_supported": False})
    assert json.loads(path.read_text(encoding="utf-8"))["models"]   # rewritten whole
    assert learned.learned_layer("anthropic", SONNET_6) == {"thinking_supported": False}


def test_learned_many_models(_isolated):
    models = {f"anthropic:claude-x-{i}": {"deny": {"thinking_supported": False}}
              for i in range(1000)}
    (_isolated / learned.FILENAME).write_text(json.dumps({"version": 1, "models": models}),
                                              encoding="utf-8")
    learned._READ_CACHE.clear()
    start = time.perf_counter()
    assert learned.learned_layer("anthropic", "claude-x-999") == {"thinking_supported": False}
    first = time.perf_counter() - start
    start = time.perf_counter()
    for _ in range(100):
        learned.learned_layer("anthropic", "claude-x-500")
    again = (time.perf_counter() - start) / 100
    assert first < 0.05 and again < 0.005


def test_learned_is_bounded(_isolated, monkeypatch):
    monkeypatch.setattr(learned, "_MAX_MODELS", 3)
    for i in range(5):
        assert learned.record_denial("anthropic", f"claude-x-{i}", {"vision": None,
                                                                    "thinking_supported": False})
    stored = json.loads((_isolated / learned.FILENAME).read_text(encoding="utf-8"))["models"]
    assert list(stored) == ["anthropic:claude-x-2", "anthropic:claude-x-3", "anthropic:claude-x-4"]


def test_learned_denial_narrows_assumed():
    assert learned.record_denial("anthropic", SONNET_6, {"thinking_supported": False,
                                                         "native_search": False,
                                                         "max_output_tokens": 64_000})
    p = _resolve(SONNET_6)
    assert p.thinking_supported is False and p.provenance["thinking_supported"] is Layer.LEARNED
    assert p.native_search is False and p.provenance["native_search"] is Layer.LEARNED
    assert p.max_output_tokens == 64_000 and p.provenance["max_output_tokens"] is Layer.LEARNED
    # a limit only goes down; a higher number later changes nothing
    learned.record_denial("anthropic", SONNET_6, {"max_output_tokens": 100_000})
    assert _resolve(SONNET_6).max_output_tokens == 64_000
    # a denial on one route is not the other route's
    assert _resolve(VERTEX_CLAUDE + SONNET_6).thinking_supported is True


def test_learned_unknown_limit_is_not_known():
    learned.record_denial("vertex", "gemini-4-pro", {"max_output_tokens": None})
    from server.engine_rebuild.model_router import get_model_config
    cfg = get_model_config(VERTEX_GEMINI + "gemini-4-pro")
    assert cfg.max_output_known is False


def test_learned_cannot_deny_manifest():
    learned.record_denial("anthropic", "claude-sonnet-5-5", {"thinking_supported": False,
                                                             "native_search": False})
    p = _resolve("claude-sonnet-5-5")
    assert p.thinking_supported is True and p.provenance["thinking_supported"] is Layer.MANIFEST
    assert p.native_search is True and p.provenance["native_search"] is Layer.MANIFEST


def test_user_and_live_outrank_learned(_isolated):
    learned.record_denial("anthropic", SONNET_6, {"thinking_supported": False})
    p = resolve(SONNET_6, {"provider": "anthropic", "model": SONNET_6,
                           "capability_overrides": {"thinking_supported": True}})
    assert p.thinking_supported is True and p.provenance["thinking_supported"] is Layer.USER
    (_isolated / "capability_cache.json").write_text(json.dumps(
        {"models": {SONNET_6: {"axes": {"thinking_supported": True}}}}), encoding="utf-8")
    q = _resolve(SONNET_6)
    assert q.thinking_supported is True and q.provenance["thinking_supported"] is Layer.LIVE


def test_manifest_row_clears_learned(monkeypatch):
    learned.record_denial("anthropic", SONNET_6, {"thinking_supported": False})
    assert _resolve(SONNET_6).thinking_supported is False
    real = load_manifest()
    entries = dict(real.entries)
    entries[SONNET_6] = copy.deepcopy(entries["claude-sonnet-5-5"])
    monkeypatch.setattr(resolver, "_cached_manifest", lambda: Manifest(real.version, entries))
    p = _resolve(SONNET_6)
    assert p.thinking_supported is True and p.provenance["thinking_supported"] is Layer.MANIFEST


def test_clear_forgets_learned():
    """Edge 3: the person's reset forgets what was learned for that model only."""
    learned.record_denial("anthropic", SONNET_6, {"thinking_supported": False})
    learned.record_denial("anthropic", "claude-opus-6", {"thinking_supported": False})
    assert learned.clear("anthropic", "claude-sonnet-6") is True
    assert _resolve(SONNET_6).thinking_supported is True
    assert _resolve("claude-opus-6").thinking_supported is False
    assert learned.clear("anthropic", SONNET_6) is False


def test_two_denials_both_kept():
    barrier = threading.Barrier(8)

    def deny(i):
        barrier.wait()
        axis = "thinking_supported" if i % 2 else "effort_supported"
        learned.record_denial("anthropic", f"claude-x-{i // 2}", {axis: False})

    threads = [threading.Thread(target=deny, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for n in range(4):
        assert learned.learned_layer("anthropic", f"claude-x-{n}") == {
            "thinking_supported": False, "effort_supported": False}


def test_learned_path_is_runtime(_isolated, tmp_path):
    assert learned.learned_path() == _isolated / learned.FILENAME
    other = tmp_path / "elsewhere"
    assert learned.learned_path(str(other)) == other / learned.FILENAME
    learned.record_denial("anthropic", "../../evil/claude-x-1", {"thinking_supported": False})
    assert [p.name for p in _isolated.iterdir()] == [learned.FILENAME]
    assert not (tmp_path / "evil").exists()


def test_learned_cannot_deny_outside_its_axes():
    assert learned.DENIABLE <= set(__import__(
        "server.engine_rebuild.capabilities.profile", fromlist=["AXIS_CLASSES"]).AXIS_CLASSES)
    assert learned.record_denial("anthropic", SONNET_6, {"vision": False}) is False
    assert learned.learned_layer("anthropic", SONNET_6) == {}


# ===========================================================================
# N3 -- the bridges (Anthropic)
# ===========================================================================

def _anthropic_400(message, body="default"):
    if body == "default":
        body = {"type": "error", "error": {"type": "invalid_request_error", "message": message},
                "request_id": "req_test"}
    response = httpx.Response(
        400, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"),
        json=body if isinstance(body, dict) else None)
    return anthropic.BadRequestError(message, response=response, body=body)


def _anthropic_500():
    response = httpx.Response(
        500, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"), json={})
    return anthropic.InternalServerError("boom", response=response, body={})


class _FakeStream:
    def __init__(self, exc):
        self._exc = exc

    async def __aenter__(self):
        if self._exc is not None:
            raise self._exc
        return self

    async def __aexit__(self, *_a):
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        raise StopAsyncIteration


class _FakeAnthropic:
    def __init__(self, errors):
        self.errors = list(errors)
        self.calls: list[dict] = []
        self.messages = self

    def stream(self, **params):
        self.calls.append(copy.deepcopy(params))
        return _FakeStream(self.errors.pop(0) if self.errors else None)


def _ctx(model_id, mode=None, effort="high"):
    from server.engine_rebuild.effort_system import EffortLevel
    from server.engine_rebuild.model_router import get_model_config
    from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
    from server.engine_rebuild.turn_handler import TurnContext
    return TurnContext(
        messages=({"role": "user", "content": [{"type": "text", "text": "hi"}]},),
        system_blocks=("S",), enabled_tools=(), model_config=get_model_config(model_id),
        thinking_spec=ThinkingSpec(mode=mode or ThinkingMode.ADAPTIVE),
        effort_level=EffortLevel(effort) if effort else None,
        session_id="newmodels-test", api_key="stub-key", vertex_project="p")


def _run_anthropic(monkeypatch, errors, model_id=SONNET_6):
    from server.engine_rebuild import anthropic_stream
    fake = _FakeAnthropic(errors)
    monkeypatch.setattr(anthropic_stream.anthropic, "AsyncAnthropic", lambda **_kw: fake)
    events, raised = [], None

    async def run():
        async for ev in anthropic_stream.stream_anthropic(_ctx(model_id)):
            events.append(ev)
    try:
        asyncio.run(run())
    except Exception as exc:  # noqa: BLE001 -- the test inspects it
        raised = exc
    return fake, events, raised


def _learned(model_id=SONNET_6, routing="anthropic"):
    learned._READ_CACHE.clear()
    return learned.learned_layer(routing, model_id)


def test_each_assumed_field_is_retryable():
    """Checklist 1 / runtime-args: every field the Anthropic builder adds
    because of an inferred axis maps to a learnable denial; the Vertex
    builder's two are matched by their patterns."""
    from server.engine_rebuild import anthropic_stream, vertex_stream
    from server.engine_rebuild.thinking_config import ThinkingMode
    params = anthropic_stream._build_request_params(_ctx(SONNET_6))
    inferred = field_retry.inferred_axes(SONNET_6)
    added = [k for k in params if k not in ("model", "messages", "system", "extra_headers")]
    added += field_retry._betas(params)
    added += ["thinking.display", "thinking.block_binding.prefix_mismatch_behavior"]
    assert {"thinking", "output_config", "max_tokens"} <= set(added)
    for name in added:
        if name == "max_tokens":
            assert field_retry.limit_is_assumed(SONNET_6)
            continue
        denies = field_retry.field_axes(name, params)
        assert denies and set(denies) <= set(inferred) and set(denies) <= learned.DENIABLE, name
    body = vertex_stream._build_request_body(_ctx(VERTEX_GEMINI + "gemini-4-pro",
                                                  ThinkingMode.ENABLED))
    gen = body["generationConfig"]
    assert set(gen) == {"thinkingConfig", "maxOutputTokens"}
    assert field_retry._VERTEX_THINKING.search("thinkingConfig")
    assert field_retry._VERTEX_THINKING.search("generation_config.thinking_config")
    assert field_retry._VERTEX_LIMIT.search("maxOutputTokens")
    # a rowed model owes nothing to ASSUMED: no limit retry is turned on
    assert not field_retry.limit_is_assumed("claude-sonnet-5-5")


def test_anthropic_refusal_is_learned_and_retried(monkeypatch):
    """Edge 2: a field the provider renamed is learned once; the retry runs."""
    fake, events, raised = _run_anthropic(
        monkeypatch, [_anthropic_400("output_config: Extra inputs are not permitted")])
    assert raised is None and len(fake.calls) == 2
    assert "output_config" in fake.calls[0] and "output_config" not in fake.calls[1]
    assert _learned() == {"effort_supported": False}
    from server.engine_rebuild.model_router import get_model_config
    assert get_model_config(SONNET_6).supports_effort is False
    p = _resolve(SONNET_6)
    assert p.provenance["effort_supported"] is Layer.LEARNED
    assert p.thinking_supported is True                     # only what was refused


def test_anthropic_rowed_model_refusal_not_learned(monkeypatch):
    fake, _events, raised = _run_anthropic(
        monkeypatch, [_anthropic_400("output_config: Extra inputs are not permitted")],
        model_id="claude-sonnet-5-5")
    assert raised is None and len(fake.calls) == 2          # self-heal as before
    assert _learned("claude-sonnet-5-5") == {}              # its own row decided it


def test_assumed_limit_lowered_and_learned(monkeypatch):
    fake, _events, raised = _run_anthropic(monkeypatch, [_anthropic_400(
        "max_tokens: 128000 > 64000, which is the maximum allowed number of output "
        "tokens for claude-sonnet-6")])
    assert raised is None and [c["max_tokens"] for c in fake.calls] == [128_000, 64_000]
    assert _learned() == {"max_output_tokens": 64_000}
    assert _resolve(SONNET_6).max_output_tokens == 64_000
    # negative: a rowed model's limit is a fact -- the 400 is returned
    fake2, _e, raised2 = _run_anthropic(monkeypatch, [_anthropic_400(
        "max_tokens: 128000 > 64000, which is the maximum allowed number of output "
        "tokens for claude-sonnet-5-5")], model_id="claude-sonnet-5-5")
    assert isinstance(raised2, TurnError) and len(fake2.calls) == 1


def test_400_no_body_unchanged(monkeypatch):
    fake, _events, raised = _run_anthropic(monkeypatch, [_anthropic_400("bad", body=None)])
    assert isinstance(raised, TurnError) and raised.code == "bad_request"
    assert len(fake.calls) == 1 and _learned() == {}


def test_400_unparsable_unchanged(monkeypatch):
    for body in ("<html>oops</html>",
                 {"error": {"message": '"weird": {"a": "b\\"c"}, nested {"x": [1]}'}},
                 {"error": "not an object"}):
        fake, _events, raised = _run_anthropic(monkeypatch, [_anthropic_400("bad", body=body)])
        assert isinstance(raised, TurnError), body
        assert len(fake.calls) == 1 and _learned() == {}, body


def test_400_huge_body_capped(monkeypatch):
    far = "x" * (field_retry.BODY_CAP + 10) + " 'output_config' is not supported"
    _fake, _events, _raised = _run_anthropic(monkeypatch, [_anthropic_400(far)])
    assert _learned() == {}                                 # past the cap: not read
    from server.engine_rebuild import request_self_heal
    request_self_heal.reset_self_heal_memory()             # self-heal read it whole
    near = "output_config: Extra inputs are not permitted " + "y" * 200_000
    fake, _events, raised = _run_anthropic(monkeypatch, [_anthropic_400(near)])
    assert raised is None and _learned() == {"effort_supported": False}


def test_400_foreign_field_unretried(monkeypatch):
    """Edge 7: a prompt problem is not a field problem."""
    for message in ("messages.0.content: text content blocks must be non-empty",
                    "prompt is too long: 250000 tokens > 200000 maximum",
                    "temperature: must be at most 1"):
        fake, _events, raised = _run_anthropic(monkeypatch, [_anthropic_400(message)])
        assert isinstance(raised, TurnError), message
        assert len(fake.calls) == 1 and _learned() == {}, message


def test_retry_once_only(monkeypatch):
    fake, _events, raised = _run_anthropic(monkeypatch, [
        _anthropic_400("output_config: Extra inputs are not permitted"),
        _anthropic_400("thinking: Extra inputs are not permitted")])
    assert isinstance(raised, TurnError) and len(fake.calls) == 2


def test_retry_then_5xx_normal_rules(monkeypatch):
    fake, _events, raised = _run_anthropic(monkeypatch, [
        _anthropic_400("output_config: Extra inputs are not permitted"), _anthropic_500()])
    assert isinstance(raised, TurnError) and raised.retriable is True
    assert len(fake.calls) == 2


def test_learned_write_fails_retry_runs(monkeypatch, caplog):
    caplog.set_level(logging.WARNING)

    def broken(*_a, **_k):
        raise OSError("disk full")
    monkeypatch.setattr(learned, "_atomic_write", broken)
    fake, _events, raised = _run_anthropic(
        monkeypatch, [_anthropic_400("output_config: Extra inputs are not permitted")])
    assert raised is None and len(fake.calls) == 2
    assert any("could not save" in r.getMessage() for r in caplog.records)
    events, ctxs, raised_v = _run_vertex(monkeypatch, [_vertex_400("thinkingConfig")])
    assert raised_v is None and len(ctxs) == 2
    [notice] = [e for e in events if isinstance(e, ModelNotice)]
    assert "will leave it out" not in notice.text           # nothing was saved


# ===========================================================================
# N3 -- the bridges (Vertex)
# ===========================================================================

GEMINI_4 = VERTEX_GEMINI + "gemini-4-pro"


def _vertex_400(name, extra=""):
    text = f"Invalid JSON payload received. Unknown name \"{name}\" at 'generation_config': " \
           f"Cannot find field.{extra}"
    return TurnError(code="vertex_bad_request", message="Google Cloud refused the request.",
                     status=400, upstream_body=json.dumps({"error": {
                         "code": 400, "message": text, "status": "INVALID_ARGUMENT",
                         "details": [{"@type": "type.googleapis.com/google.rpc.BadRequest",
                                      "fieldViolations": [{"field": "generation_config",
                                                           "description": text}]}]}}))


def _run_vertex(monkeypatch, errors, model_id=GEMINI_4):
    from server.engine_rebuild import vertex_stream
    from server.engine_rebuild.thinking_config import ThinkingMode
    queue, ctxs = list(errors), []

    async def once(context):
        ctxs.append(context)
        if queue:
            raise queue.pop(0)
        yield TextDelta(text="ok")
    monkeypatch.setattr(vertex_stream, "_stream_vertex_once", once)
    events, raised = [], None

    async def run():
        async for ev in vertex_stream.stream_vertex(_ctx(model_id, ThinkingMode.ENABLED)):
            events.append(ev)
    try:
        asyncio.run(run())
    except Exception as exc:  # noqa: BLE001
        raised = exc
    return events, ctxs, raised


def _vertex_body(context):
    from server.engine_rebuild import vertex_stream
    return vertex_stream._build_request_body(context)["generationConfig"]


def test_vertex_assumed_thinking_refused_retried(monkeypatch):
    events, ctxs, raised = _run_vertex(monkeypatch, [_vertex_400("thinkingConfig")])
    assert raised is None and len(ctxs) == 2
    assert "thinkingConfig" in _vertex_body(ctxs[0])
    assert "thinkingConfig" not in _vertex_body(ctxs[1])
    assert _learned("gemini-4-pro", "vertex")["thinking_supported"] is False
    assert _resolve(GEMINI_4).thinking_supported is False
    assert any(isinstance(e, TextDelta) for e in events)


def test_vertex_assumed_limit_refused_retried(monkeypatch):
    err = TurnError(code="vertex_bad_request", message="m", status=400, upstream_body=json.dumps(
        {"error": {"code": 400, "message": "The specified maxOutputTokens value is out of range."}}))
    _events, ctxs, raised = _run_vertex(monkeypatch, [err])
    assert raised is None and len(ctxs) == 2
    assert "maxOutputTokens" in _vertex_body(ctxs[0])
    assert "maxOutputTokens" not in _vertex_body(ctxs[1])
    assert _learned("gemini-4-pro", "vertex") == {"max_output_tokens": None}


def test_vertex_rowed_model_400_unchanged(monkeypatch):
    _events, ctxs, raised = _run_vertex(monkeypatch, [_vertex_400("thinkingConfig")],
                                        model_id=VERTEX_GEMINI + "gemini-3-pro")
    assert isinstance(raised, TurnError) and len(ctxs) == 1


def test_vertex_400_variants_unchanged(monkeypatch):
    cases = [
        TurnError(code="x", message="m", status=400, upstream_body=None),            # no body
        TurnError(code="x", message="m", status=400, upstream_body="<html>"),       # unparsable
        TurnError(code="x", message="m", status=400,
                  upstream_body=json.dumps({"error": {"message": "contents: empty part"}})),
        TurnError(code="x", message="m", status=400,
                  upstream_body="z" * (field_retry.BODY_CAP + 5) + "thinkingConfig"),
        TurnError(code="x", message="m", status=403, upstream_body="thinkingConfig"),
    ]
    for err in cases:
        _events, ctxs, raised = _run_vertex(monkeypatch, [err])
        assert raised is err and len(ctxs) == 1, err.upstream_body


def test_vertex_retry_once_and_5xx(monkeypatch):
    _e, ctxs, raised = _run_vertex(monkeypatch, [_vertex_400("thinkingConfig"),
                                                 _vertex_400("maxOutputTokens")])
    assert isinstance(raised, TurnError) and raised.status == 400 and len(ctxs) == 2
    # once learned, the axis is no longer assumed: a repeat 400 is returned
    _e, ctxs, raised = _run_vertex(monkeypatch, [_vertex_400("thinkingConfig")])
    assert raised.status == 400 and len(ctxs) == 1
    learned.clear("vertex", "gemini-4-pro")
    down = TurnError(code="vertex_unavailable", message="m", retriable=True, status=503)
    _e, ctxs, raised = _run_vertex(monkeypatch, [_vertex_400("thinkingConfig"), down])
    assert raised is down and raised.retriable and len(ctxs) == 2


def test_vertex_error_after_text_not_retried(monkeypatch):
    from server.engine_rebuild import vertex_stream
    calls = []

    async def once(context):
        calls.append(context)
        yield TextDelta(text="partial")
        raise _vertex_400("thinkingConfig")
    monkeypatch.setattr(vertex_stream, "_stream_vertex_once", once)

    async def run():
        async for _ev in vertex_stream.stream_vertex(_ctx(GEMINI_4)):
            pass
    with pytest.raises(TurnError):
        asyncio.run(run())
    assert len(calls) == 1


def test_denial_notice_text(monkeypatch):
    events, _ctxs, _raised = _run_vertex(monkeypatch, [_vertex_400("thinkingConfig")])
    [notice] = [e for e in events if isinstance(e, ModelNotice)]
    assert notice.text == ("Gemini 4 Pro does not accept thinking here, so HyperRelay sent "
                           "your message again without it and will leave it out for this model.")
    assert notice.text.isascii() and "thinkingConfig" not in notice.text
    _fake, a_events, _r = _run_anthropic(
        monkeypatch, [_anthropic_400("output_config: Extra inputs are not permitted")])
    [a_notice] = [e for e in a_events if isinstance(e, ModelNotice)]
    assert "sent your message again" in a_notice.text and "output_config" not in a_notice.text
    assert field_retry.spoken_name(SONNET_6) == "Claude Sonnet 6"
    assert field_retry.spoken_name(VERTEX_CLAUDE + "claude-opus-5-5") == "Claude Opus 5.5"
    assert field_retry.spoken_name("gemini-3.1-pro") == "Gemini 3.1 Pro"
    assert field_retry.spoken_name("") == "This model"


# ===========================================================================
# Fix round 1 -- F1: a refused built-in web search falls back and is learned
# ===========================================================================

NEW_CLAUDE = "claude-newfamily-1"        # ROUTE native search, no line
OLD_GEMINI = "gemini-1.0-pro"            # ROUTE grounding (the CQ review's probe)
_SEARCH_OK_ANTHROPIC = {"model": "claude-opus-5-5", "content": [{
    "type": "text", "text": "An answer.",
    "citations": [{"type": "web_search_result_location", "url": "https://a.example/x",
                   "title": "A", "cited_text": "excerpt"}]}]}
_SEARCH_OK_GEMINI = {"candidates": [{
    "content": {"parts": [{"text": "A grounded answer."}]},
    "groundingMetadata": {"groundingChunks": [{"web": {"uri": "https://g.example/y",
                                                       "title": "G"}}]}}]}


class _SearchResp:
    def __init__(self, status=200, body=None, text=None):
        self.status_code = status
        self._body = body if body is not None else {}
        self.text = text if text is not None else json.dumps(self._body)

    def json(self):
        return self._body


class _SearchSession:
    def __init__(self, script, calls):
        self._script, self._calls = script, calls

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def post(self, url, **kw):
        self._calls.append({"url": url, **kw})
        return self._script[min(len(self._calls) - 1, len(self._script) - 1)]


@pytest.fixture
def search_http(monkeypatch):
    """Script both search transports; returns {"anthropic"|"gemini": (script, calls)}."""
    from server.engine_rebuild.providers import anthropic_native_search as ans
    from server.engine_rebuild.providers import gemini_grounding as gg
    from server.engine_rebuild.tools import web_search as ws
    wires = {"anthropic": ([_SearchResp(200, _SEARCH_OK_ANTHROPIC)], []),
             "gemini": ([_SearchResp(200, _SEARCH_OK_GEMINI)], [])}
    monkeypatch.setattr(ans, "_open_http_session", lambda: _SearchSession(*wires["anthropic"]))
    monkeypatch.setattr(gg, "_http_client_factory", lambda: _SearchSession(*wires["gemini"]))
    monkeypatch.setattr(ws, "_retry_pause", lambda: None)
    return wires


def _script(wires, route, *items):
    wires[route][0][:] = list(items)


def _search(model, delegate=None, **kw):
    from server.engine_rebuild.tool_base import ToolContext
    from server.engine_rebuild.tools import web_search as ws
    ctx = ToolContext(session_id="s1", agent_id="agent-x", working_dir=".", model=model,
                      api_key="sk-fake-test", web_search_delegate_model=delegate,
                      web_search_delegate_api_key="sk-fake-delegate" if delegate else None,
                      **kw)
    return ws.WebSearchTool().execute({"query": "latest python release"}, ctx)


def _a_err(message):
    return _SearchResp(400, {"type": "error", "error": {
        "type": "invalid_request_error", "message": message}})


def _g_err(message, status=400):
    return _SearchResp(status, {"error": {"code": status, "message": message,
                                          "status": "INVALID_ARGUMENT"}})


_A_TOOL_TYPE = ("tools.0: Input tag 'web_search_20250305' found using 'type' does not "
                "match any of the expected tags")


def test_refused_route_search_falls_to_delegate(search_http):
    """Anthropic: a ROUTE-offered search the API refuses is learned off and THIS
    search runs through the delegate; the next search goes there directly."""
    _script(search_http, "anthropic", _a_err(_A_TOOL_TYPE))
    out = _search(NEW_CLAUDE, delegate="gemini-2.5-flash")
    assert out.is_error is False, out.content
    assert json.loads(out.content)["provider"] == "gemini"
    assert len(search_http["anthropic"][1]) == 1 and len(search_http["gemini"][1]) == 1
    assert _learned(NEW_CLAUDE) == {"native_search": False}
    p = _resolve(NEW_CLAUDE)
    assert p.native_search is False and p.provenance["native_search"] is Layer.LEARNED
    assert p.tool_calling is True                          # only the search was refused
    again = _search(NEW_CLAUDE, delegate="gemini-2.5-flash")
    assert again.is_error is False
    assert len(search_http["anthropic"][1]) == 1           # never asked again
    assert len(search_http["gemini"][1]) == 2


def test_refused_route_search_without_a_delegate_says_the_setting(search_http):
    _script(search_http, "anthropic", _a_err("'web_search' is not supported on this model"))
    out = _search(NEW_CLAUDE)
    assert out.is_error is True
    assert "Web search delegate" in out.content and "malformed" not in out.content
    assert out.content.isascii()
    assert _learned(NEW_CLAUDE) == {"native_search": False}


def test_refused_search_delegate_that_is_the_same_model_does_not_loop(search_http):
    _script(search_http, "anthropic", _a_err(_A_TOOL_TYPE))
    out = _search(NEW_CLAUDE, delegate=NEW_CLAUDE)
    assert out.is_error is True and "Web search delegate" in out.content
    assert len(search_http["anthropic"][1]) == 1


def test_refused_route_search_falls_to_delegate_google(search_http):
    """Google: a ROUTE-offered grounding the API refuses, on the dev API and on
    Vertex, falls to the delegate and is learned under the id the shell reads."""
    for model in (OLD_GEMINI, VERTEX_GEMINI + OLD_GEMINI):
        learned.forget(OLD_GEMINI)
        _script(search_http, "gemini", _g_err("Search Grounding is not supported."))
        sent = len(search_http["gemini"][1])
        out = _search(model, delegate="claude-opus-5-5")
        assert out.is_error is False, (model, out.content)
        assert len(search_http["gemini"][1]) == sent + 1      # Google was asked first
        assert json.loads(out.content)["provider"] == "anthropic"
        for route in ("google", "vertex"):                     # every gate agrees
            assert _learned(OLD_GEMINI, routing=route) == {"native_search": False}, model
        assert _resolve(model).native_search is False


def test_rowed_search_400_unchanged(search_http):
    """A model whose OWN row offers search: its 400 is the old error, nothing is
    learned and the delegate is not asked (Anthropic)."""
    _script(search_http, "anthropic", _a_err(_A_TOOL_TYPE))
    out = _search("claude-opus-5-5", delegate="gemini-2.5-flash")
    assert out.is_error is True and "malformed" in out.content
    assert _learned("claude-opus-5-5") == {}
    assert search_http["gemini"][1] == []


def test_rowed_search_400_unchanged_google(search_http):
    _script(search_http, "gemini", _g_err("Search Grounding is not supported."))
    out = _search("gemini-2.5-flash", delegate="claude-opus-5-5")
    assert out.is_error is True and "malformed" in out.content
    assert _learned("gemini-2.5-flash", routing="google") == {}
    assert search_http["anthropic"][1] == []


@pytest.mark.parametrize("resp", [
    _a_err("tools.0.allowed_domains: 'not a domain' is not a valid domain"),
    _a_err("messages.0.content: the query is empty"),
    _a_err("messages.0.content: 'web_search tools' is not a valid query"),  # the query echoed
    _SearchResp(400, None, text=""),                       # no body
    _SearchResp(400, None, text="<html>bad gateway</html>"),  # not JSON
    _SearchResp(400, None, text=json.dumps({"error": {"message": "x" * 9000 + " tools"}})),
    _SearchResp(401, {"error": {"message": "tools: bad key"}}),
    _SearchResp(429, {"error": {"message": "tools: slow down"}}),
], ids=["domains", "another-field", "query-echoed", "no-body", "unparsable", "past-the-cap", "auth", "rate"])
def test_search_400_naming_nothing_we_added_unchanged(search_http, resp):
    _script(search_http, "anthropic", resp)
    out = _search(NEW_CLAUDE, delegate="gemini-2.5-flash")
    assert out.is_error is True
    assert _learned(NEW_CLAUDE) == {}
    assert search_http["gemini"][1] == []


def test_google_400_naming_another_field_unchanged(search_http):
    _script(search_http, "gemini", _g_err("contents.parts must not be empty"))
    out = _search(OLD_GEMINI, delegate="claude-opus-5-5")
    assert out.is_error is True and _learned(OLD_GEMINI, routing="google") == {}


# ===========================================================================
# Fix round 1 -- F2: tool calling a model refuses is turned off
# ===========================================================================

SEARCH_PREVIEW = "gpt-4o-search-preview"   # ROUTE tool calling (the CQ review's probe)
_TOOL = {"name": "read_file", "description": "Read a file.",
         "input_schema": {"type": "object", "properties": {}}}


def _tools_ctx(model_id, provider=None):
    ctx = _ctx(model_id)
    if provider is not None:
        ctx =dataclasses.replace(ctx, model_config=dataclasses.replace(
            ctx.model_config, provider=provider))
    return dataclasses.replace(ctx, enabled_tools=(_TOOL,))


def _run_anthropic_tools(monkeypatch, errors, model_id=NEW_CLAUDE, chat="newmodels-test"):
    from server.engine_rebuild import anthropic_stream
    fake = _FakeAnthropic(errors)
    monkeypatch.setattr(anthropic_stream.anthropic, "AsyncAnthropic", lambda **_kw: fake)
    events, raised = [], None

    async def run():
        ctx = dataclasses.replace(_tools_ctx(model_id), session_id=chat)
        async for ev in anthropic_stream.stream_anthropic(ctx):
            events.append(ev)
    try:
        asyncio.run(run())
    except Exception as exc:  # noqa: BLE001 -- the test inspects it
        raised = exc
    return fake, events, raised


def test_refused_route_tools_learned_and_retried(monkeypatch):
    """Anthropic: a ROUTE tool grant the API refuses is learned off, this turn is
    sent once more without tools, and later turns leave them out up front."""
    fake, events, raised = _run_anthropic_tools(
        monkeypatch, [_anthropic_400("tools: tool use is not supported for this model")])
    assert raised is None and len(fake.calls) == 2
    assert "tools" in fake.calls[0] and "tools" not in fake.calls[1]
    assert _learned(NEW_CLAUDE) == {"tool_calling": False}
    p = _resolve(NEW_CLAUDE)
    assert p.tool_calling is False and p.provenance["tool_calling"] is Layer.LEARNED
    [notice] = [e for e in events if isinstance(e, ModelNotice)]
    assert "tools" in notice.text and notice.text.isascii()
    fake2, events2, raised2 = _run_anthropic_tools(monkeypatch, [])
    assert raised2 is None and len(fake2.calls) == 1 and "tools" not in fake2.calls[0]
    assert not any(isinstance(e, ModelNotice) for e in events2)   # this chat was told
    _f3, events3, _r3 = _run_anthropic_tools(monkeypatch, [], chat="another-chat")
    [told] = [e for e in events3 if isinstance(e, ModelNotice)]     # a new chat is told once
    assert "refused HyperRelay's tools earlier" in told.text


def _openai_400(param, message="this model does not support it"):
    body = json.dumps({"error": {"message": message, "type": "invalid_request_error",
                                 "param": param, "code": "unsupported_parameter"}})
    return TurnError(code="bad_request", message="OpenAI HTTP 400", upstream_body=body,
                     status=400)


def _run_responses(model_id, payload, errors):
    from server.engine_rebuild import request_self_heal as rsh
    sent: list[dict] = []
    errors = list(errors)

    async def attempt(params):
        sent.append(copy.deepcopy(params))
        if errors:
            raise errors.pop(0)
        yield TextDelta(text="ok")

    async def run():
        out = []
        async for ev in rsh.run_with_self_heal(
                provider=rsh.OPENAI, model=model_id, params=payload, attempt=attempt,
                named_field=rsh.openai_named_field, chat="c1"):
            out.append(ev)
        return out
    try:
        return sent, asyncio.run(run()), None
    except TurnError as exc:
        return sent, [], exc


def _responses_payload(model_id, search=False):
    tools = [{"type": "function", "name": "read_file", "parameters": {"type": "object"}}]
    if search:
        tools.append({"type": "web_search"})
    return {"model": model_id, "input": [{"role": "user", "content": "hi"}],
            "stream": True, "tools": tools, "tool_choice": "auto"}


def test_refused_route_tools_learned_and_retried_responses():
    sent, events, raised = _run_responses(
        SEARCH_PREVIEW, _responses_payload(SEARCH_PREVIEW), [_openai_400("tools")])
    assert raised is None and len(sent) == 2
    assert "tools" in sent[0] and "tools" not in sent[1] and "tool_choice" not in sent[1]
    assert _learned(SEARCH_PREVIEW, routing="openai") == {"tool_calling": False}
    assert any(isinstance(e, ModelNotice) for e in events)
    assert _resolve(SEARCH_PREVIEW).tool_calling is False


def test_refused_tools_keep_a_row_granted_search_entry(monkeypatch):
    """Mixed: function tools ROUTE-granted, search from the row -- a bare 'tools'
    refusal drops only the function tools; the row's search entry stays."""
    from server.engine_rebuild import provider_field_retry as field_retry
    monkeypatch.setattr(field_retry, "inferred_axes", lambda _m: frozenset({"tool_calling"}))
    sent, _events, raised = _run_responses(
        SEARCH_PREVIEW, _responses_payload(SEARCH_PREVIEW, search=True),
        [_openai_400("tools")])
    assert raised is None and len(sent) == 2
    assert sent[1]["tools"] == [{"type": "web_search"}] and "tool_choice" not in sent[1]


def test_refused_assumed_in_stream_search_entry_dropped():
    """Responses: an ASSUMED native search riding the stream (gpt-6 continues
    gpt-5.5) refused by index is learned off; the function tools stay."""
    sent, _events, raised = _run_responses(
        "gpt-6", _responses_payload("gpt-6", search=True), [_openai_400("tools[1].type")])
    assert raised is None and len(sent) == 2
    assert [t["type"] for t in sent[1]["tools"]] == ["function"]
    assert sent[1]["tool_choice"] == "auto"
    assert _learned("gpt-6", routing="openai") == {"native_search": False}
    assert _resolve("gpt-6").tool_calling is True


def test_row_granted_tools_never_dropped(monkeypatch):
    """A model whose OWN row grants tools: a 400 naming tools is raised as
    before, unretried and unlearned -- on Anthropic, Responses and chat."""
    fake, _events, raised = _run_anthropic_tools(
        monkeypatch, [_anthropic_400("tools: tool use is not supported for this model")],
        model_id="claude-opus-5-5")
    assert isinstance(raised, TurnError) and len(fake.calls) == 1
    assert _learned("claude-opus-5-5") == {}
    sent, _e, raised = _run_responses("gpt-5", _responses_payload("gpt-5"),
                                      [_openai_400("tools")])
    assert isinstance(raised, TurnError) and len(sent) == 1
    assert _learned("gpt-5", routing="openai") == {}
    calls, _ev, raised = _run_chat(monkeypatch, "gpt-5", [_chat_400("tools"), _CHAT_OK])
    assert isinstance(raised, TurnError) and len(calls) == 1


@pytest.mark.parametrize("name", ["tools.0.input_schema", "messages", "temperature"])
def test_tools_400_naming_a_tool_definition_is_not_a_refusal(name):
    """A 400 about one tool's definition (our schema) or another field is not
    the model refusing tools: never learned, tools never dropped."""
    sent, _events, raised = _run_responses(
        SEARCH_PREVIEW, _responses_payload(SEARCH_PREVIEW), [_openai_400(name)] * 2)
    assert _learned(SEARCH_PREVIEW, routing="openai") == {}
    assert all("tools" in s for s in sent)


_CHAT_OK = {"status": 200, "lines": ()}


def _chat_400(param):
    return {"status": 400, "body": json.dumps({"error": {
        "message": "this model does not support tools", "param": param}}).encode()}


class _ChatResp:
    def __init__(self, status, body, lines):
        self.status_code, self._body, self._lines = status, body, lines
        self.headers = {}

    async def aread(self):
        return self._body

    async def aiter_lines(self):
        for line in self._lines:
            yield line


class _ChatCM:
    def __init__(self, resp):
        self._resp = resp

    async def __aenter__(self):
        return self._resp

    async def __aexit__(self, *a):
        return False


def _run_chat(monkeypatch, model_id, script):
    from server.engine_rebuild import openai_stream
    from server.engine_rebuild.model_router import Provider as P
    calls: list[dict] = []
    script = list(script)

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def stream(self, method, url, json=None, headers=None):
            calls.append(copy.deepcopy(json))
            spec = script.pop(0)
            return _ChatCM(_ChatResp(spec["status"], spec.get("body", b""),
                                     spec.get("lines", ())))

    monkeypatch.setattr(openai_stream.httpx, "AsyncClient", _Client)
    ctx = dataclasses.replace(_tools_ctx(model_id, P.OPENAI_COMPAT),
                              base_url="https://compat.example/v1")
    events, raised = [], None

    async def run():
        async for ev in openai_stream.stream_openai(ctx):
            events.append(ev)
    try:
        asyncio.run(run())
    except TurnError as exc:
        raised = exc
    return calls, events, raised


def test_refused_route_tools_learned_and_retried_chat(monkeypatch):
    """Chat completions: the same refusal on the OpenAI-compatible wire."""
    calls, events, raised = _run_chat(monkeypatch, SEARCH_PREVIEW,
                                      [_chat_400("tools"), _CHAT_OK])
    assert raised is None and len(calls) == 2
    assert "tools" in calls[0] and "tools" not in calls[1]
    assert _learned(SEARCH_PREVIEW, routing="openai") == {"tool_calling": False}
    assert any(isinstance(e, ModelNotice) for e in events)
    calls2, _ev2, raised2 = _run_chat(monkeypatch, SEARCH_PREVIEW, [_CHAT_OK])
    assert raised2 is None and len(calls2) == 1 and "tools" not in calls2[0]


def test_refused_tools_retry_once_only(monkeypatch):
    calls, _events, raised = _run_chat(monkeypatch, SEARCH_PREVIEW,
                                       [_chat_400("tools"), _chat_400("tools"), _CHAT_OK])
    assert isinstance(raised, TurnError) and len(calls) == 2


def test_tool_calling_is_deniable_and_only_where_inferred():
    assert "tool_calling" in learned.DENIABLE
    learned.record_denial("openai", "gpt-5", {"tool_calling": False})
    assert _resolve("gpt-5").tool_calling is True           # its row outranks it


# ===========================================================================
# Fix round 1 -- F3: the person can clear what was learned
# ===========================================================================

def _verify_handler(body):
    from unittest.mock import MagicMock
    raw = json.dumps(body).encode("utf-8")
    h = MagicMock()
    h.rfile.read = MagicMock(return_value=raw)
    h.headers.get = MagicMock(return_value=str(len(raw)))
    h._status = []
    h.send_response = lambda status: h._status.append(status)
    return h


def _verify(monkeypatch, models):
    from server.engine_rebuild.capabilities import vertex_verify as vv
    from server.routes import engine_rebuild_agent_capabilities as mod

    async def fake_verify(*_a, **_k):
        return {"provider": "vertex", "models": models, "candidate_sources": {},
                "truncated": False}
    monkeypatch.setattr(vv, "verify_models", fake_verify)
    h = _verify_handler({"api_key": "fake-vertex-key", "provider": "vertex"})
    assert mod.handle_post(h, "/api/engine-rebuild/agent-capabilities/verify-models") is True
    return h._status[-1]


def test_verify_clears_learned(monkeypatch, _isolated):
    """Settings > Model providers > verify: every VERIFIED model forgets what was
    learned for it (both spellings Vertex uses); an unverified one keeps it; a
    model with nothing learned and a missing file are fine."""
    path = learned.learned_path()
    assert not path.exists()
    assert _verify(monkeypatch, [{"model_id": "gemini-4-pro", "verified": True}]) == 200
    assert not path.exists()                                # the file missing: nothing made
    learned.record_denial("google", "gemini-4-pro", {"thinking_supported": False})
    learned.record_denial("vertex", "gemini-4-pro", {"max_output_tokens": 8000})
    learned.record_denial("google", "gemini-4-flash", {"thinking_supported": False})
    assert _verify(monkeypatch, [
        {"model_id": "gemini-4-pro", "display_name": "", "verified": True},
        {"model_id": "gemini-9-nothing-learned", "display_name": "", "verified": True},
        {"model_id": "gemini-4-flash", "display_name": "", "verified": False},
    ]) == 200
    assert _learned("gemini-4-pro", routing="google") == {}
    assert _learned("gemini-4-pro", routing="vertex") == {}
    assert _learned("gemini-4-flash", routing="google") == {"thinking_supported": False}


# ===========================================================================
# Checklist 7 -- every rowed model resolves exactly as before
# ===========================================================================

# Before this job (master 8586b93f9, live layer isolated): id -> (sha256[:12]
# of the row as it stood, sha256[:16] of the resolved profile). A row edited
# later is that edit's own business, so only unchanged rows are compared.
# Exception: the 38 rows reasonday-d1 rewrote (Claude effort levels, default
# and interleaved fact; gpt-5-mini / gpt-5-search levels) carry hashes
# regenerated in its fix round 1, after proving each differs from master only
# by effort_tiers and the two new axes -- so they stay compared, not skipped.
# reasonday-d3 fix 1 (2026-11-18): the 10 entries of claude-haiku-4, -haiku-4-5,
# -opus-4, -sonnet-4 and -sonnet-4.5 (bare and Vertex) carry hashes regenerated
# after proving each differs from the old row and profile only by
# effort_supported (now false: the claude-api reference gives these models no
# effort parameter) and the effort_default / effort_tiers it drops.
_ROWED_BEFORE = {
    "claude-": ("27b1cf3db917", "ac51494811e8e42d"),
    "claude-3-": ("47b303030fea", "0ea5977f9678ae9f"),
    "claude-3-haiku": ("a006e0d632dd", "edbc8d8781c511bf"),
    "claude-3-opus": ("27ef8d6c482a", "2f19aa97a03b5cce"),
    "claude-3-sonnet": ("551672ae479e", "5b6b8635ced7d6a1"),
    "claude-fable-5": ("a392c354eb42", "61f5ddbf7d7c1f56"),
    "claude-fable-5-1": ("db5eaccf940f", "9a21866616c70525"),
    "claude-fable-5-2": ("9426832fe64c", "80890a7de0941259"),
    "claude-haiku-3.5": ("16480225e1c3", "a28c3df31af6d258"),
    "claude-haiku-4": ("d559777cfa2f", "13529e0f4e9ee14a"),
    "claude-haiku-4-5": ("23fbd243d45c", "e76adce8135d3c88"),
    "claude-opus-4": ("c2c106534cc0", "4f0ab6292a81b7e6"),
    "claude-opus-4-6": ("2483e28119e0", "34f1e1ebcccd2d23"),
    "claude-opus-4-7": ("0454f0f16678", "4cfef6dca1539586"),
    "claude-opus-4-8": ("605c427015bf", "97c70205b0197041"),
    "claude-opus-4.5": ("ff3e7d6fe9b2", "bb4de0ad5b1365ec"),
    "claude-opus-5": ("00d17932dd9d", "f21feb3fb353ffed"),
    "claude-opus-5-5": ("c3c7a5ad5b09", "41fe126974a3891e"),
    "claude-sonnet-4": ("6965b4feeb8e", "1eea0103debf31b8"),
    "claude-sonnet-4-6": ("2d9c85058db9", "7680a9da90553e05"),
    "claude-sonnet-4.5": ("912913b935de", "e87e894109bbf467"),
    "claude-sonnet-5": ("527067610d80", "d8625f7fe68d01f7"),
    "claude-sonnet-5-5": ("1ab06980adfe", "763bb6b22ff36f2d"),
    "deepseek-": ("c3db21a2270a", "b334588d690b1417"),
    "deepseek-chat": ("14d7cd054d78", "0d5e76ac05cc5969"),
    "deepseek-r1": ("811803030f84", "f1f740ee685c7351"),
    "deepseek-reasoner": ("40c8883d7707", "33c20be26dfea50b"),
    "default": ("a2638b78e3ce", "4bdd8d0b21bcbf18"),
    "gemini": ("1a9429a40865", "25b5a87940d3a700"),
    "gemini-": ("f8aed523670f", "79e822cab76c5abb"),
    "gemini-1.5-pro": ("ce635de58f84", "a2d290b36f8186fc"),
    "gemini-2.0-flash": ("d2af81c7448e", "60f287d625446c2c"),
    "gemini-2.5-flash": ("c74d60ca8c79", "d802143ce8a341f9"),
    "gemini-2.5-flash-lite": ("b33a7c095fb5", "10d7216704ece51a"),
    "gemini-2.5-pro": ("49f4344db471", "4100a13ba426a6b2"),
    "gemini-3-flash": ("5ee44d7ba27a", "c3863def9010e91c"),
    "gemini-3-flash-preview": ("610af85e2e1c", "040b6e34fa74789a"),
    "gemini-3-pro": ("09c0cdb22596", "d7ae0110af0392d5"),
    "gemini-3-pro-preview": ("0d0934f5c6c5", "6b0cde560d9053a4"),
    "gemini-3.1-pro": ("96b8e8c3381a", "37fcd65c15b5c9a9"),
    "gemini-3.1-pro-preview": ("bc8e74f20f42", "6c6c46148882374d"),
    "gemini-3.5-flash": ("16d5caf01f4b", "9b649788092b0be5"),
    "gemini-3.5-flash-lite": ("0877689c17e2", "f4f386d58c5b0664"),
    "gemini-4-argon": ("f0487b90e323", "d40972bfa47385bd"),
    "gpt-": ("4279c033182b", "bdbc2ba4aac2fb50"),
    "gpt-4-turbo": ("9833393f9e3d", "eafddca77ce678d0"),
    "gpt-4.1": ("36a1d88da4a1", "b5a9f6634db589e6"),
    "gpt-4.1-mini": ("d85ae8d51907", "e53d2af56d20fcaa"),
    "gpt-4o": ("ee14ef6976ea", "23ab677b3729af1a"),
    "gpt-4o-mini": ("a6907ddfb44c", "d1a5f907d6cdb17b"),
    "gpt-5": ("616f409bea92", "9122a7cdf13bdac7"),
    "gpt-5-mini": ("3bf9c96489c6", "8246cb60353a8535"),
    "gpt-5-search": ("bf32e3f84855", "2dbb88e269e460cf"),
    "gpt-5.1": ("daf840eb4a70", "52b6d99734f80d42"),
    "gpt-5.2": ("83209ba75eaa", "ca87673d01803490"),
    "gpt-5.5": ("ec5f97caee68", "3c608f5e5c2f9a47"),
    "grok": ("cff36a91c1c8", "c67f3ee064d1387f"),
    "grok-3": ("a5836762773d", "e11df8184dbda10b"),
    "grok-3-mini": ("645f13bb7d70", "dfc6d10aa0d80f17"),
    "grok-4": ("8dbd47609865", "333a554b0bb96a0b"),
    "grok-4-1-fast": ("80c2f897d498", "43eb1ee60d68fc63"),
    "grok-4-1-fast-reasoning": ("41dfd5dbf541", "19adcc78eaa59f18"),
    "grok-4-1-reasoning-gdep": ("36f5158bf1ed", "b7e956ca6e3cb3c6"),
    "grok-4-fast": ("143626b4f0e7", "fa6f9e60348493f0"),
    "grok-4.5": ("9164d37441f4", "20eb7469400c035a"),
    "grok-code": ("ac9ed3f0d324", "113675cb0c336f74"),
    "grok-code-fast-1": ("619836aa832f", "3d9b67f4d235f71c"),
    "haiku": ("e36ff9c378c2", "f13904ae5db79403"),
    "o1": ("61a455a4e5b1", "bcac65d8ac7825be"),
    "o1-mini": ("ddda7b62997d", "5ccaa9de7e9371a2"),
    "o1-preview": ("d464c9f59c59", "e7970f5efaf449f2"),
    "o3": ("8e5872837ea5", "7c22d400ea7442fa"),
    "o3-mini": ("6defe7ae48ee", "aa1a35f23f750498"),
    "o4-": ("4279c033182b", "96abcc2495dbd1c8"),
    "o4-mini": ("2f532c49f44b", "5a526c394ac436f2"),
    "opus": ("ba8dfacf3f95", "aa0d8770cfe3eb87"),
    "publishers/anthropic/models/claude-": ("27b1cf3db917", "650e5b9e6b0e16f5"),
    "publishers/anthropic/models/claude-3-": ("47b303030fea", "fd8c9b3144e5579e"),
    "publishers/anthropic/models/claude-3-haiku": ("a006e0d632dd", "9639e173c8bc193e"),
    "publishers/anthropic/models/claude-3-opus": ("27ef8d6c482a", "99485f06812a471c"),
    "publishers/anthropic/models/claude-3-sonnet": ("551672ae479e", "1b919aaba468d21d"),
    "publishers/anthropic/models/claude-fable-5": ("a392c354eb42", "25b2e452af2482a7"),
    "publishers/anthropic/models/claude-fable-5-1": ("db5eaccf940f", "fd5091b205d55d0d"),
    "publishers/anthropic/models/claude-fable-5-2": ("9426832fe64c", "a4e43b8ea2f25551"),
    "publishers/anthropic/models/claude-haiku-3.5": ("16480225e1c3", "cbb62aaae8c23863"),
    "publishers/anthropic/models/claude-haiku-4": ("d559777cfa2f", "4a0932b846fcd8ff"),
    "publishers/anthropic/models/claude-haiku-4-5": ("23fbd243d45c", "844227db55487ce5"),
    "publishers/anthropic/models/claude-opus-4": ("c2c106534cc0", "587b9b7559cab2cc"),
    "publishers/anthropic/models/claude-opus-4-6": ("2483e28119e0", "4243257614a82f64"),
    "publishers/anthropic/models/claude-opus-4-7": ("0454f0f16678", "ccf4721c053d8c3f"),
    "publishers/anthropic/models/claude-opus-4-8": ("605c427015bf", "9e40793cbc2ab66b"),
    "publishers/anthropic/models/claude-opus-4.5": ("ff3e7d6fe9b2", "82b9807152921031"),
    "publishers/anthropic/models/claude-opus-5": ("00d17932dd9d", "f04141a97c1a066d"),
    "publishers/anthropic/models/claude-opus-5-5": ("c3c7a5ad5b09", "aa5d17f53568f4da"),
    "publishers/anthropic/models/claude-sonnet-4": ("6965b4feeb8e", "f1ebaedff0c8e636"),
    "publishers/anthropic/models/claude-sonnet-4-6": ("2d9c85058db9", "016fca1c598d0663"),
    "publishers/anthropic/models/claude-sonnet-4.5": ("912913b935de", "54238a898777b8ad"),
    "publishers/anthropic/models/claude-sonnet-5": ("527067610d80", "de0d52324fa99b54"),
    "publishers/anthropic/models/claude-sonnet-5-5": ("1ab06980adfe", "036f61c8d76de0cb"),
    "sonnet": ("ad61e512b121", "e197a736fa4c6fbf"),
}


def _canon(p) -> str:
    d = dataclasses.asdict(p)
    d["provenance"] = {k: v.value for k, v in sorted(p.provenance.items())}
    # reasonday-d1 added two axes; a row that does not state them hashes as
    # it did before they existed (their floor values carry no fact).
    # geminicache added cache_prefix_growth_min_tokens the same way (floor 0),
    # vertexpriority vertex_priority (False) and vertex_regions (()).
    for axis, floor in (("effort_default", ""), ("interleaved_beta_unneeded", False),
                        ("cache_prefix_growth_min_tokens", 0),
                        ("vertex_priority", False), ("vertex_regions", ())):
        if d.get(axis) == floor:
            d.pop(axis, None)
            d["provenance"].pop(axis, None)
    return json.dumps(d, sort_keys=True, default=list)


def test_rowed_models_unchanged():
    entries = load_manifest().entries
    compared = 0
    for mid, (row_hash, profile_hash) in _ROWED_BEFORE.items():
        entry = entries.get(mid.split(VERTEX_CLAUDE, 1)[-1])
        if entry is None or hashlib.sha256(json.dumps(
                entry, sort_keys=True).encode()).hexdigest()[:12] != row_hash:
            continue
        p = _resolve(mid)
        assert hashlib.sha256(_canon(p).encode()).hexdigest()[:16] == profile_hash, (
            mid, _canon(p))
        compared += 1
    # 90 before aimakeup-d fix round 1, which changed the temperature axis of
    # the ten Claude rows the provider says refuse sampling (their row hashes
    # moved, so they and their Vertex twin drop out of this comparison)
    assert compared >= 79


# ===========================================================================
# N6 -- the tripwire: every line's next version works
# ===========================================================================

_VERSION = re.compile(r"^(v?)(\d{1,3})$")


def _lines() -> dict[tuple, str]:
    """{name words: newest row}, derived from the manifest's own rows."""
    best: dict[tuple, tuple[tuple, str]] = {}
    for key in load_manifest().entries:
        norm = normalize_model_id(key)
        if norm.endswith("-"):
            continue                                     # a family stem, not a model
        segs = [s for s in norm.split("-") if s]
        versions = tuple(int(m.group(2)) for s in segs if (m := _VERSION.match(s)))
        if not versions:
            continue                                     # no number to go up from
        words = tuple(s for s in segs if not _VERSION.match(s))
        if words not in best or versions > best[words][0]:
            best[words] = (versions, key)
    return {words: key for words, (_v, key) in best.items()}


def _next_version(key: str) -> str:
    segs = [s for s in normalize_model_id(key).split("-") if s]
    out, bumped = [], False
    for seg in segs:
        m = _VERSION.match(seg)
        if m and not bumped:
            out.append(f"{m.group(1)}{int(m.group(2)) + 1}")
            bumped = True
        elif m and bumped and out and _VERSION.match(out[-1]):
            continue                                     # 5-5 -> 6, not 6-5
        else:
            out.append(seg)
    return "-".join(out)


def test_every_line_next_version_works():
    lines = _lines()
    assert len(lines) >= 15
    routes = load_route_facts()
    checked = []
    for newest in sorted(lines.values()):
        nxt = _next_version(newest)
        before, after = _resolve(newest), _resolve(nxt)
        route = routes.get(after.routing_provider, {})
        assert after.tool_calling >= before.tool_calling, (nxt, newest)
        if route.get("tool_calling"):
            assert after.tool_calling is True, nxt
        assert after.native_search >= before.native_search, (nxt, newest)
        assert after.context_window >= before.context_window, (nxt, newest)
        assert after.max_output_tokens >= before.max_output_tokens, (nxt, newest)
        assert after.thinking_supported >= before.thinking_supported, (nxt, newest)
        checked.append(nxt)
    assert len(checked) == len(lines)
