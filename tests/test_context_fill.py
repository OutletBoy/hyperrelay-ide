"""chatsize-c -- the IDE reads the chat's TRUE size after every provider call.

Plan: docs/PLANS/loop-mods/2026-11-20-chatsize-the-seat-sees-its-true-size-and-steers-its-refresh-point.md
("Revision 2026-11-21 03:10", C1-C3 and the part-c Inputs table; every test
name in that table is a test here, in tests/test_context_inspect.py, or in
the page-side file tests/test_context_fill_ui.js run from here under node).

C1: one reading per call -- the LAST call's full prompt size (Anthropic:
input + cache read + cache write; every other provider: its own prompt
figure, which already counts the cached part), the model's window from the
resolved capability profile, and the time read. A reading, never a sum.

Every provider's usage here is a recorded usage block driven through that
bridge's OWN usage reader, then through the real ``stream_turn``: no network,
no model call.
"""
from __future__ import annotations

import asyncio
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from server.engine_rebuild import context_fill as cf
from server.engine_rebuild.context_stats import (
    _reset_stats_stores_for_tests,
    get_session_stats_store,
)
from server.engine_rebuild.model_router import ModelConfig, Provider
from server.engine_rebuild.stream_events import (
    CacheTokensUsed,
    ContextStatsEvent,
    InputTokensUsed,
    OutputTokensUsed,
    TextDelta,
    TurnComplete,
)
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.turn_handler import StreamRestarted, TurnContext, stream_turn
from server.engine_rebuild.usage_gate import UsageGate
from server.engine_rebuild.workload import WorkloadKind

REPO_ROOT = Path(__file__).resolve().parent.parent
UI_TEST = REPO_ROOT / "tests" / "test_context_fill_ui.js"


# ---------------------------------------------------------------- the rig

@pytest.fixture(autouse=True)
def _clean_stores():
    _reset_stats_stores_for_tests()
    yield
    _reset_stats_stores_for_tests()


@pytest.fixture
def clock(monkeypatch):
    """The reading's clock, moved by hand: ``clock.now``."""
    class _Clock:
        now = 1_800_000_000.0
    c = _Clock()
    monkeypatch.setattr(cf, "_now", lambda: c.now)
    return c


def _ctx(session, provider=Provider.ANTHROPIC, model="claude-opus-5-5"):
    return TurnContext(
        messages=({"role": "user", "content": "hello"},),
        system_blocks=("You are a test agent.",),
        enabled_tools=(),
        model_config=ModelConfig(
            model_id=model, provider=provider, max_output_tokens=4096,
            supports_thinking=False, supports_vision=False,
            supports_effort=False, context_window=200_000,
        ),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED),
        workload_kind=WorkloadKind.INTERACTIVE,
        session_id=session,
    )


def _call(ctx, events):
    """One provider call through the real stream_turn; its stats event."""
    async def stream_fn(_context):
        for event in events:
            yield event

    async def run():
        return [e async for e in stream_turn(ctx, stream_fn)]

    out = asyncio.run(run())
    stats = [e for e in out if isinstance(e, ContextStatsEvent)]
    assert len(stats) == 1, [type(e).__name__ for e in out]
    assert any(isinstance(e, TurnComplete) for e in out)
    return stats[0]


def _anthropic_cache(read=0, written=0, uncached=0):
    return CacheTokensUsed(
        cache_written_tokens=written, cache_read_tokens=read,
        uncached_input_tokens=uncached,
        source_fields=("cache_creation_input_tokens", "cache_read_input_tokens", "input_tokens"),
    )


def _usage(prompt, out=40):
    return [TextDelta(text="ok"), InputTokensUsed(tokens=prompt), OutputTokensUsed(tokens=out)]


# ------------------------------------------------- C1: a call's usage row

def test_first_call_reads_its_real_size(clock):
    """Each call reads ITS OWN size, from the first call on -- never 0, never
    the sum of the calls so far (the summing mutant goes red here)."""
    ctx = _ctx("s-first")
    first = _call(ctx, _usage(5_000))
    assert first.fill is not None and first.fill.tokens == 5_000
    second = _call(ctx, _usage(5_200))
    assert second.fill.tokens == 5_200
    # The billed sums stay what they were: every call added in.
    assert second.input_tokens == 10_200


def test_three_rounds_on_a_warm_cache_read_the_third_call_not_the_sum(clock):
    """The plan's done-test rig: three tool rounds on Anthropic with a warm
    cache read the third call's prompt (input + cache read + cache write)."""
    ctx = _ctx("s-rig")
    rounds = [(300, 0, 20_000), (250, 20_000, 1_200), (180, 21_200, 900)]
    last = None
    for uncached, read, written in rounds:
        last = _call(ctx, [InputTokensUsed(tokens=uncached),
                           _anthropic_cache(read=read, written=written, uncached=uncached),
                           OutputTokensUsed(tokens=60)])
    assert last.fill.tokens == 180 + 21_200 + 900
    assert last.fill.basis == cf.BASIS_INPUT_PLUS_CACHE


def test_no_usage_keeps_the_last_with_its_age(clock):
    ctx = _ctx("s-nousage")
    _call(ctx, _usage(8_000))
    clock.now += 125
    later = _call(ctx, [TextDelta(text="no usage this call")])
    assert later.fill.tokens == 8_000
    assert later.fill.age_sec == 125


def test_a_torn_usage_writes_no_reading(clock):
    ctx = _ctx("s-torn", provider=Provider.OPENAI, model="gpt-5")
    for torn in ("5000", True, -3, 12.5, None):
        event = _call(ctx, [InputTokensUsed(tokens=torn), OutputTokensUsed(tokens=1)])
        assert event.fill is None, torn
    assert get_session_stats_store("s-torn").last_fill is None


def test_past_the_window_shows_over_100(clock):
    ctx = _ctx("s-over", model="claude-3-haiku-20240307")      # a 200K window
    event = _call(ctx, _usage(250_000))
    assert event.fill.window == 200_000
    reading = get_session_stats_store("s-over").last_fill
    assert reading.percent == pytest.approx(125.0)
    assert cf.fill_words(reading) == "250K of 200K, 125%"


def test_a_retry_records_once(clock):
    """A retried call re-sends its usage: the last value seen counts, once."""
    ctx = _ctx("s-retry")
    event = _call(ctx, [
        InputTokensUsed(tokens=6_000), _anthropic_cache(read=1_000, uncached=6_000),
        StreamRestarted(attempt=2),
        InputTokensUsed(tokens=6_000), _anthropic_cache(read=1_000, uncached=6_000),
        OutputTokensUsed(tokens=10),
    ])
    assert event.fill.tokens == 7_000


def test_a_retry_never_mixes_the_dropped_attempts_cache_in(clock):
    ctx = _ctx("s-retry-mix")
    event = _call(ctx, [
        InputTokensUsed(tokens=6_000), _anthropic_cache(read=30_000, uncached=6_000),
        StreamRestarted(attempt=2),
        InputTokensUsed(tokens=6_000), OutputTokensUsed(tokens=10),
    ])
    assert event.fill.tokens == 6_000


def test_two_chats_keep_their_own_reading(clock):
    a, b = _ctx("s-chat-a"), _ctx("s-chat-b")
    _call(a, _usage(1_000))
    _call(b, _usage(90_000))
    assert get_session_stats_store("s-chat-a").last_fill.tokens == 1_000
    assert get_session_stats_store("s-chat-b").last_fill.tokens == 90_000


def test_a_failed_record_fails_open(clock, monkeypatch):
    from server.engine_rebuild import context_stats

    def broken(self, reading):
        raise OSError("disk gone")

    monkeypatch.setattr(context_stats.ContextStatsStore, "record_fill", broken)
    event = _call(_ctx("s-broken"), _usage(4_000))     # the turn still ends
    assert event.fill is None
    assert event.input_tokens == 4_000


def test_the_size_words(clock):
    one_m = cf.FillReading(tokens=166_700, window=1_000_000, window_known=True,
                           basis=cf.BASIS_PROMPT, at=clock.now)
    assert cf.fill_words(one_m) == "166.7K of 1M, 17%"
    unknown = cf.FillReading(tokens=64_000, window=128_000, window_known=False,
                             basis=cf.BASIS_PROMPT, at=clock.now)
    assert cf.fill_words(unknown) == "64K of 128K (window not known), 50%"
    assert cf.fill_words(None) == "size not read yet"
    clock.now += 16 * 60
    assert cf.fill_words(one_m) == "size not read for 16 min"
    clock.now += 3 * 3600
    assert cf.fill_words(one_m) == "size not read for 3 h"


def test_a_new_chat_reads_zero_only_when_the_provider_says_zero(clock):
    event = _call(_ctx("s-zero"), [_anthropic_cache(), OutputTokensUsed(tokens=1)])
    assert event.fill.tokens == 0
    assert cf.fill_words(get_session_stats_store("s-zero").last_fill) == "0K of 1M, 0%"


# ---------------------------------------- C1: each provider's prompt figure

def test_no_cache_figure_uses_the_prompt_figure(clock):
    event = _call(_ctx("s-nocache"), _usage(12_345))
    assert event.fill.tokens == 12_345
    assert event.fill.basis == cf.BASIS_PROMPT


def test_cache_without_input_writes_no_reading(clock):
    """Outside Anthropic the prompt figure IS the size; a cache receipt alone
    is never turned into one."""
    ctx = _ctx("s-cacheonly", provider=Provider.OPENAI, model="gpt-5")
    cache = CacheTokensUsed(cache_written_tokens=0, cache_read_tokens=1_920,
                            uncached_input_tokens=86,
                            source_fields=("prompt_tokens_details.cached_tokens",))
    event = _call(ctx, [cache, OutputTokensUsed(tokens=5)])
    assert event.fill is None


def test_anthropic_all_cached_counts_the_cache(clock):
    """input_tokens 0 (everything served from the cache): the bridge sends no
    InputTokensUsed at all, and the cache read is the chat's size."""
    from server.engine_rebuild.anthropic_stream import _process_event
    events = _process_event(_message_start(_Usage(
        input_tokens=0, cache_creation_input_tokens=0, cache_read_input_tokens=41_000)), {}, {}, {})
    assert not any(isinstance(e, InputTokensUsed) for e in events)
    event = _call(_ctx("s-allcached"), events + [OutputTokensUsed(tokens=30)])
    assert event.fill.tokens == 41_000


def test_cached_part_is_not_added_twice(clock):
    ctx = _ctx("s-twice", provider=Provider.OPENAI, model="gpt-5")
    from server.engine_rebuild.openai_stream import _harvest_usage
    events = _harvest_usage({"prompt_tokens": 2_006, "completion_tokens": 3,
                             "prompt_tokens_details": {"cached_tokens": 1_920}}, UsageGate())
    assert _call(ctx, events).fill.tokens == 2_006
    # A cached figure ABOVE the prompt figure (a rolling-total race): still
    # the prompt figure, never prompt + cached.
    events = _harvest_usage({"prompt_tokens": 1_000, "completion_tokens": 3,
                             "prompt_tokens_details": {"cached_tokens": 1_500}}, UsageGate())
    assert _call(ctx, events).fill.tokens == 1_000


class _Usage:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def _message_start(usage):
    class _Obj:
        pass
    msg, event = _Obj(), _Obj()
    msg.usage = usage
    event.type, event.message = "message_start", msg
    return event


class _GoogleMeta:
    def __init__(self, prompt, cached, candidates):
        self.prompt_token_count = prompt
        self.cached_content_token_count = cached
        self.candidates_token_count = candidates


class _GoogleChunk:
    def __init__(self, meta):
        self.usage_metadata = meta


def _anthropic_events():
    from server.engine_rebuild.anthropic_stream import _process_event
    return _process_event(_message_start(_Usage(
        input_tokens=120, cache_creation_input_tokens=3_000,
        cache_read_input_tokens=41_000)), {}, {}, {})


def _google_events():
    from server.engine_rebuild.google_stream import _extract_usage
    return _extract_usage(_GoogleChunk(_GoogleMeta(10_000, 8_192, 50)), UsageGate())


def _vertex_events():
    from server.engine_rebuild.vertex_stream import _extract_usage

    async def run():
        block = {"usageMetadata": {"promptTokenCount": 6_000, "candidatesTokenCount": 80,
                                   "cachedContentTokenCount": 2_048}}
        return [e async for e in _extract_usage(block, UsageGate())]
    return asyncio.run(run())


def _openai_chat_events():
    from server.engine_rebuild.openai_stream import _harvest_usage
    return _harvest_usage({"prompt_tokens": 2_006, "completion_tokens": 300,
                           "prompt_tokens_details": {"cached_tokens": 1_920}}, UsageGate())


def _responses_events():
    from server.engine_rebuild.responses_stream import _UsageEmitter, _extract_usage
    return _extract_usage({"input_tokens": 5_000, "output_tokens": 120,
                           "input_tokens_details": {"cached_tokens": 4_608}}, _UsageEmitter())


def _deepseek_events():
    from server.engine_rebuild.deepseek_stream import _UsageEmitter, _harvest_usage
    return _harvest_usage({"prompt_tokens": 3_000, "completion_tokens": 90,
                           "prompt_cache_hit_tokens": 2_816,
                           "prompt_cache_miss_tokens": 184}, _UsageEmitter())


def _xai_events():
    from server.engine_rebuild.xai_stream import _UsageEmitter, _extract_usage
    return _extract_usage({"prompt_tokens": 8_000, "completion_tokens": 200,
                           "prompt_tokens_details": {"cached_tokens": 7_500}}, _UsageEmitter())


# (name, provider, model, recorded usage driven through the bridge, the
# provider's own prompt size by its docs, the basis)
PROVIDERS = [
    ("anthropic", Provider.ANTHROPIC, "claude-opus-5-5", _anthropic_events, 120 + 3_000 + 41_000,
     "input_plus_cache"),
    ("google", Provider.GOOGLE, "gemini-2.5-pro", _google_events, 10_000, "prompt_figure"),
    ("vertex", Provider.VERTEX, "gemini-2.5-pro", _vertex_events, 6_000, "prompt_figure"),
    ("openai_chat", Provider.OPENAI, "gpt-5", _openai_chat_events, 2_006, "prompt_figure"),
    ("openai_responses", Provider.OPENAI, "gpt-5", _responses_events, 5_000, "prompt_figure"),
    ("deepseek", Provider.DEEPSEEK, "deepseek-chat", _deepseek_events, 3_000, "prompt_figure"),
    ("xai", Provider.XAI, "grok-4", _xai_events, 8_000, "prompt_figure"),
]


@pytest.mark.parametrize("name,provider,model,events,size,basis", PROVIDERS,
                         ids=[p[0] for p in PROVIDERS])
def test_each_provider_reads_its_true_size(clock, name, provider, model, events, size, basis):
    recorded = events()
    assert any(isinstance(e, CacheTokensUsed) for e in recorded), name   # the fixture is warm
    event = _call(_ctx("s-" + name, provider=provider, model=model), recorded)
    assert event.fill is not None, name
    assert event.fill.tokens == size, name
    assert event.fill.basis == basis, name


def test_the_cache_outside_set_is_closed_and_covered():
    """ADR-072: the one enumerated set (providers whose prompt figure leaves
    the cached part out) is exactly the providers the table above reads as
    input + cache, and every bridge with a cache reader has a row above."""
    from server.engine_rebuild.cache_telemetry import USAGE_MAPPING_POSITIONS
    outside = {p[1].value for p in PROVIDERS if p[5] == "input_plus_cache"}
    assert set(cf.CACHE_OUTSIDE_PROMPT) == outside
    # Only the Anthropic reader maps a prompt figure that excludes the cache
    # (cache_usage_mapping's asymmetry note); every row read by it is in the set.
    by_anthropic = {p for p, (mod, _fn, _st) in USAGE_MAPPING_POSITIONS.items()
                    if mod == "anthropic_stream"}
    assert by_anthropic == set(cf.CACHE_OUTSIDE_PROMPT)
    # Every bridge that reads a cache receipt has a recorded fixture above.
    driven = {"anthropic_stream", "google_stream", "vertex_stream", "openai_stream",
              "responses_stream", "deepseek_stream", "xai_stream"}
    assert {mod for mod, _fn, _st in USAGE_MAPPING_POSITIONS.values()} <= driven


# --------------------------------------------------------- C1: the window

def test_unknown_window_says_so(clock):
    event = _call(_ctx("s-unknown", model="totally-unknown-model-xyz"), _usage(64_000))
    assert event.fill.window == cf.FLOOR_WINDOW and event.fill.window_known is False
    assert "window not known" in cf.fill_words(get_session_stats_store("s-unknown").last_fill)


def _profile_with_window(monkeypatch, value):
    from server.engine_rebuild import capabilities

    real = capabilities.resolve

    def fake(model, record):
        prof = real(model, record)
        object.__setattr__(prof, "context_window", value)
        return prof
    monkeypatch.setattr(capabilities, "resolve", fake)


def test_a_torn_window_says_so(clock, monkeypatch):
    _profile_with_window(monkeypatch, "a lot")
    assert cf.window_for("claude-opus-5-5") == (cf.FLOOR_WINDOW, False)
    _profile_with_window(monkeypatch, True)
    assert cf.window_for("claude-opus-5-5") == (cf.FLOOR_WINDOW, False)


def test_a_resolver_that_raises_says_window_not_known(clock, monkeypatch):
    from server.engine_rebuild import capabilities

    def boom(model, record):
        raise RuntimeError("no profile")
    monkeypatch.setattr(capabilities, "resolve", boom)
    assert cf.window_for("claude-opus-5-5") == (cf.FLOOR_WINDOW, False)


def test_a_1m_window(clock):
    event = _call(_ctx("s-1m", model="claude-opus-5-5"), _usage(166_700))
    assert event.fill.window == 1_000_000 and event.fill.window_known is True
    assert cf.fill_words(get_session_stats_store("s-1m").last_fill) == "166.7K of 1M, 17%"


def test_a_zero_window_never_divides(clock, monkeypatch):
    _profile_with_window(monkeypatch, 0)
    assert cf.window_for("claude-opus-5-5") == (cf.FLOOR_WINDOW, False)
    event = _call(_ctx("s-zero-window"), _usage(1_000))
    assert event.fill.window == cf.FLOOR_WINDOW and event.fill.window_known is False


def test_a_model_switch_takes_the_new_window(clock):
    _call(_ctx("s-switch", model="claude-3-haiku-20240307"), _usage(10_000))
    assert get_session_stats_store("s-switch").last_fill.window == 200_000
    _call(_ctx("s-switch", model="claude-opus-5-5"), _usage(11_000))
    assert get_session_stats_store("s-switch").last_fill.window == 1_000_000


def test_the_wire_carries_the_reading():
    """The context_stats frame carries the reading as ``fill`` (null when none)."""
    from server.engine_rebuild.sse_format import format_sse_event
    from server.engine_rebuild.stream_events import ContextFill
    import json
    base = dict(input_tokens=1, output_tokens=2, thinking_tokens=0, tool_result_tokens=0,
                system_tokens=0, history_tokens=0, manifest_tokens=0, soft_limit=1,
                hard_limit=2, strategy="normal", session_id_hash="0" * 64)
    frame = format_sse_event(ContextStatsEvent(**base, fill=ContextFill(
        tokens=166_700, window=1_000_000, window_known=True, basis="prompt_figure", age_sec=3)))
    payload = json.loads(frame.split("data: ", 1)[1])
    assert payload["fill"] == {"tokens": 166_700, "window": 1_000_000, "window_known": True,
                               "basis": "prompt_figure", "age_sec": 3}
    empty = json.loads(format_sse_event(ContextStatsEvent(**base)).split("data: ", 1)[1])
    assert empty["fill"] is None


# ------------------------------------------- C2: the meter, run under node

def _node():
    node = shutil.which("node")
    assert node, "node is not on PATH, so the meter's tests never run. Not a skip."
    return node


def _node_case(name):
    assert UI_TEST.exists(), UI_TEST
    done = subprocess.run([_node(), "--test", "--test-name-pattern", "^%s$" % name, str(UI_TEST)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=120, cwd=str(REPO_ROOT), env=dict(os.environ))
    out = done.stdout + done.stderr
    assert done.returncode == 0, out[-3000:]
    assert re.search(r"^# pass 1$", out, flags=re.M), "the case did not run:\n" + out[-2000:]
    assert re.search(r"^# fail 0$", out, flags=re.M)


def test_meter_no_reading_never_zero():
    _node_case("test_meter_no_reading_never_zero")


def test_meter_torn_event():
    _node_case("test_meter_torn_event")


def test_meter_over_100():
    _node_case("test_meter_over_100")


def test_meter_stale_says_its_age():
    _node_case("test_meter_stale_says_its_age")


def test_meter_two_tabs_same_reading():
    _node_case("test_meter_two_tabs_same_reading")


def test_meter_last_event_wins():
    _node_case("test_meter_last_event_wins")


def test_meter_words_and_tip():
    _node_case("test_meter_words_and_tip")


def test_client_passes_the_fill_on():
    _node_case("test_client_passes_the_fill_on")


def test_meter_and_tool_say_the_same_words(clock):
    """The page's words and the server's words, from one table of cases."""
    cases = [(166_700, 1_000_000, True, 0), (250_000, 200_000, True, 0),
             (64_000, 128_000, False, 0), (0, 1_000_000, True, 0),
             (1_250_000, 1_000_000, True, 0), (999, 128_000, True, 0),
             (8_000, 200_000, True, 16 * 60), (8_000, 200_000, True, 3 * 3600)]
    expected = []
    for tokens, window, known, age in cases:
        reading = cf.FillReading(tokens=tokens, window=window, window_known=known,
                                 basis=cf.BASIS_PROMPT, at=clock.now - age)
        expected.append(cf.fill_words(reading))
    import json
    env = dict(os.environ, CHATSIZE_CASES=json.dumps(
        [{"tokens": t, "window": w, "window_known": k, "age_sec": a, "words": e}
         for (t, w, k, a), e in zip(cases, expected)]))
    done = subprocess.run([_node(), "--test", "--test-name-pattern", "^test_meter_parity_cases$",
                           str(UI_TEST)], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=120, cwd=str(REPO_ROOT), env=env)
    out = done.stdout + done.stderr
    assert done.returncode == 0 and re.search(r"^# pass 1$", out, flags=re.M), out[-3000:]


# ------------------------------------------- fix round 1 (F1): the chat on screen

def test_switch_clears_the_meter():
    _node_case("test_switch_clears_the_meter")


def test_a_left_chats_frame_never_draws():
    _node_case("test_a_left_chats_frame_never_draws")


def test_the_shown_chats_frame_still_draws():
    _node_case("test_the_shown_chats_frame_still_draws")
