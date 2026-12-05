"""geminicache -- a Gemini 4 run logs every call's cache read and is judged by
Google's own rule.

Plan: docs/PLANS/rebuild-engine/2026-11-18-geminicache-gemini-4-runs-log-and-judge-their-cache.md
("The facts", "The watch rule", "The per-call line", step 1). The fact is
Google's caching page, read by SUPERVISOR 2026-11-18 (01:57, Neon 18:30):
  https://aistudio.google.com/docs/caching -- "Gemini caches the full previous
  request only if the new request adds at least 2,050 tokens."

Proven here, through the real entry points (the capability resolver, the
cache-policy resolver, the loop's cache watch, the Vertex digest helper and
headless_seat.build):

  * the new axis `cache_prefix_growth_min_tokens` is 2,050 on the four
    Gemini 4 rows and 0 on the floor, a Claude row and an unknown model;
  * every excuse of the watch rule, each on its own; a hit of any size resets
    the streak; a zero read on a large previous request is a miss and two stop
    the run; the anchor is kept on warm-up calls; axis 0 is judged as before;
  * the per-call stderr line carries counts and digests only, never text;
  * the `req` / `prev` / `static` digests prove an append-only history;
  * a headless run's session map turns the relay text off.

No provider is called; keys are fake.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
_RELAY = ROOT / "tools" / "cc-relay"
# The loop folder has its own `tests` package; bind ours first (lesson 322).
import tests  # noqa: E402,F401
if str(_RELAY) not in sys.path:
    sys.path.insert(0, str(_RELAY))

from lib import api_cache_watch as watchlib  # noqa: E402

from server.engine_rebuild import cache_policy, vertex_usage  # noqa: E402
from server.engine_rebuild.capabilities.floor import floor_layer  # noqa: E402
from server.engine_rebuild.capabilities.profile import (  # noqa: E402
    AXIS_CLASSES, AxisClass, CapabilityProfile)

AXIS = "cache_prefix_growth_min_tokens"
GEMINI_4 = ("gemini-4-argon", "gemini-4-carbon", "gemini-4-hydrogen",
            "gemini-4-neon")
NEON = "gemini-4-neon"
CLAUDE = "claude-opus-5-5"
QUOTE = ("Gemini caches the full previous request only if the new request "
         "adds at least 2,050 tokens")
_MANIFEST = json.loads(
    (ROOT / "server/engine_rebuild/capabilities/manifest_data.json").read_text(
        encoding="utf-8"))["entries"]


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    """The manifest's profile: an empty live cache, no level overrides."""
    monkeypatch.setenv("HYPERRELAY_RELAY_DIR", str(tmp_path / "relay"))
    for name in ("HYPERRELAY_EFFORT_LEVEL", "HYPERRELAY_ALWAYS_ENABLE_EFFORT"):
        monkeypatch.delenv(name, raising=False)


# -- helpers --------------------------------------------------------------------

def _ctx(model=NEON, provider="vertex", session="s1", project=""):
    return SimpleNamespace(
        model_config=SimpleNamespace(provider=SimpleNamespace(value=provider),
                                     model_id=model),
        session_id=session, vertex_project=project)


def _usage(prompt, read=0):
    return {"input": prompt, "output": 10, "uncached": prompt - read,
            "cache_read": read, "cache_write": 0}


class _Run:
    """One run's watch, fed one call at a time; keeps each stderr line."""

    def __init__(self):
        self.watch = watchlib.CacheWatch()
        self.lines = []

    def call(self, prompt, read=0, ctx=None, usage=None):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            watchlib.after_call(self.watch, ctx or _ctx(),
                                usage if usage is not None else _usage(prompt,
                                                                       read))
        self.lines += [ln for ln in err.getvalue().splitlines() if ln]
        return self

    def judged(self):
        return [ln.split("judged=", 1)[1].split(" req=", 1)[0]
                for ln in self.lines]


def _warm(run, first=1_000, second=25_000, ctx=None):
    """Two warm-up calls; the second is the anchor the third call sees."""
    return run.call(first, ctx=ctx).call(second, ctx=ctx)


# ===========================================================================
# The axis
# ===========================================================================

@pytest.mark.parametrize("model", GEMINI_4)
def test_the_growth_axis_is_2050_on_each_gemini_4_row(model):
    assert _MANIFEST[model]["axes"][AXIS] == 2_050
    assert cache_policy.resolve_cache_prefix_growth_min_tokens(model) == 2_050
    assert cache_policy.resolve_cache_prefix_growth_min_tokens(
        "publishers/google/models/" + model) == 2_050


@pytest.mark.parametrize("model", GEMINI_4)
def test_each_rows_note_quotes_the_caching_page_and_its_read_date(model):
    note = _MANIFEST[model]["note"]
    assert "https://aistudio.google.com/docs/caching" in note
    assert QUOTE in note
    assert "read 2026-11-18" in note


def test_the_axis_is_0_on_the_floor_a_claude_row_and_an_unknown_model():
    assert floor_layer()[AXIS] == 0
    assert CapabilityProfile(model_id="m", routing_provider="x",
                             capability_family="x").cache_prefix_growth_min_tokens == 0
    assert AXIS_CLASSES[AXIS] is AxisClass.WIDENABLE
    assert cache_policy.resolve_cache_prefix_growth_min_tokens(CLAUDE) == 0
    assert cache_policy.resolve_cache_prefix_growth_min_tokens(
        "no-such-model-xyz") == 0
    assert cache_policy.resolve_cache_prefix_growth_min_tokens("") == 0


def test_no_row_without_the_growth_rule_carries_the_axis():
    # The page states the rule for Gemini 4 only: no other row gains it.
    carrying = sorted(m for m, row in _MANIFEST.items()
                      if AXIS in row.get("axes", {}))
    assert carrying == sorted(GEMINI_4)


# ===========================================================================
# The watch rule: each excuse on its own
# ===========================================================================

def test_warm_up_calls_are_excused():
    run = _Run().call(30_000).call(30_000)
    assert run.judged() == ["excused: warm-up"] * 2
    assert run.watch.misses_in_a_row == 0


def test_a_prompt_under_the_floor_is_excused():
    run = _warm(_Run()).call(3_000)        # Neon's floor is 4,096
    assert run.judged()[-1].startswith("excused: under the floor")
    assert run.watch.misses_in_a_row == 0


def test_a_sub_floor_start_crossing_the_floor_is_excused_once():
    # no cacheable request before it: the anchor (2,000) is under the floor
    run = _warm(_Run(), 1_000, 2_000).call(30_000)
    assert run.judged()[-1] == "excused: no cacheable request before it"
    run.call(30_600)                       # now the anchor is cacheable
    assert run.judged()[-1] == "miss"


def test_a_sub_floor_call_between_large_ones_does_not_excuse_the_next():
    # a cacheable request DID come before it in this session (call 3), so the
    # zero read after the tiny call 4 is judged (apicache fix1 kept)
    claude = _ctx(model=CLAUDE, provider="anthropic")   # floor 512, axis 0
    run = _warm(_Run(), 1_000, 25_000, ctx=claude).call(25_600, ctx=claude)
    run.call(100, ctx=claude).call(25_600, ctx=claude)
    assert run.judged()[2:] == ["miss", "excused: under the floor (512)",
                                "miss"]
    assert run.watch.misses_in_a_row == 2


def test_a_shrink_is_excused_and_starts_a_new_anchor():
    run = _warm(_Run(), 30_000, 30_000).call(20_000)
    assert run.judged()[-1] == "excused: the prompt shrank"
    assert run.watch.misses_in_a_row == 0
    run.call(20_600)                       # anchor is now 20,000
    assert run.judged()[-1] == "miss"


def test_anchor_5000_plus_600_zero_read_is_excused_by_the_growth_rule():
    # only the re-processed 2,050-token tail of a 5,000-token request is left
    # ahead of it, and 5,000 - 2,050 < 4,096: nothing cacheable remained
    run = _warm(_Run(), 1_000, 5_000).call(5_600)
    assert run.judged()[-1] == "excused: only the re-processed tail remained"
    assert run.watch.misses_in_a_row == 0


def test_a_new_session_starts_a_new_anchor():
    run = _warm(_Run(), 30_000, 30_000)
    run.call(30_600, ctx=_ctx(session="s2"))   # a key rotation's new session
    assert run.judged()[-1] == "excused: no cacheable request before it"


def test_a_new_project_starts_a_new_anchor():
    run = _warm(_Run(), 30_000, 30_000, ctx=_ctx(project="p1"))
    run.call(30_600, ctx=_ctx(project="p2"))
    assert run.judged()[-1] == "excused: no cacheable request before it"


def test_a_model_change_starts_a_new_anchor():
    run = _warm(_Run(), 30_000, 30_000, ctx=_ctx(model="gemini-4-carbon"))
    run.call(30_600, ctx=_ctx(model=NEON))
    assert run.judged()[-1] == "excused: no cacheable request before it"


# ===========================================================================
# Hits, misses and the stop
# ===========================================================================

def test_anchor_25000_plus_600_zero_read_is_a_miss_and_two_stop_the_run(tmp_path):
    run = _warm(_Run(), 1_000, 25_000).call(25_600)
    assert run.judged()[-1] == "miss"
    ctx = _ctx()
    assert watchlib.before_call(run.watch, ctx, str(tmp_path)) is None
    run.call(26_200)
    assert run.judged()[-1] == "miss"
    why = watchlib.before_call(run.watch, ctx, str(tmp_path))
    assert why and "the repeated-text discount is not working on vertex/" \
        "gemini-4-neon (2 calls, 0 cached tokens); stopped" in why


def test_a_hit_on_a_small_step_resets_the_streak():
    run = _warm(_Run(), 1_000, 25_000).call(25_600)
    assert run.watch.misses_in_a_row == 1
    run.call(25_700, read=23_000)          # +100: a small step, a real hit
    assert run.judged()[-1] == "hit"
    assert run.watch.misses_in_a_row == 0


def test_a_hit_resets_the_streak_whatever_its_size():
    run = _warm(_Run(), 1_000, 25_000).call(25_600)
    run.call(2_000, read=1_000)            # under the floor, shrunk: still a hit
    assert run.judged()[-1] == "hit"
    assert run.watch.misses_in_a_row == 0


def test_the_anchor_recorded_on_call_2_is_used_on_call_3():
    # call 2 is a warm-up, yet it sets the anchor: without it call 3 would be
    # "no cacheable request before it", not a miss
    run = _Run().call(1_000).call(25_000).call(25_600)
    assert run.judged() == ["excused: warm-up", "excused: warm-up", "miss"]
    assert "growth=+600" in run.lines[-1]


def test_a_row_with_no_growth_axis_is_judged_as_before():
    # Claude: axis 0, so the 5,000 / +600 zero read is a miss (floor 512)
    claude = _ctx(model=CLAUDE, provider="anthropic")
    run = _warm(_Run(), 1_000, 5_000, ctx=claude).call(5_600, ctx=claude)
    assert run.judged()[-1] == "miss"


def test_no_cache_event_at_all_is_still_a_zero_read():
    run = _warm(_Run(), 1_000, 25_000).call(
        0, usage={"input": 25_600, "output": 10})
    assert run.judged()[-1] == "miss"


def test_a_stream_that_errored_before_usage_prints_nothing_and_keeps_the_anchor():
    run = _warm(_Run(), 1_000, 25_000)
    vertex_usage.note_request(_ctx(), _body([_user("a")]))
    run.call(0, usage={"input": 0, "output": 0})
    assert len(run.lines) == 2 and run.watch.calls == 2
    assert vertex_usage.take_request_digests("s1") is None   # no stale digest
    run.call(25_600)
    assert run.judged()[-1] == "miss"      # anchor 25,000 still stood


# ===========================================================================
# The per-call line and the digests
# ===========================================================================

def _user(text):
    return {"role": "user", "parts": [{"text": text}]}


def _call(name, n):
    return {"role": "model", "parts": [{"functionCall": {
        "name": name, "args": {"n": n}}, "thoughtSignature": "sig%d" % n}]}


def _result(name, n):
    return {"role": "user", "parts": [{"functionResponse": {
        "name": name, "response": {"out": "r%d" % n}}}]}


def _body(contents, system="sys", tools=("grep",)):
    body = {"contents": contents,
            "generationConfig": {"maxOutputTokens": 65_536,
                                 "thinkingConfig": {"thinkingLevel": "HIGH"}},
            "systemInstruction": {"parts": [{"text": system}]},
            "tools": [{"functionDeclarations": [{"name": t} for t in tools]}],
            "toolConfig": {"functionCallingConfig": {"mode": "AUTO"}}}
    return json.dumps(body, sort_keys=True).encode("utf-8")


def _history(turns):
    contents = [_user("task")]
    for n in range(turns):
        contents += [_call("grep", n), _result("grep", n)]
    return contents


def test_prev_of_each_call_is_req_of_the_one_before_on_append_only_tool_turns():
    digests = [vertex_usage.request_digests(_body(_history(n)))
               for n in range(4)]
    for before, after in zip(digests, digests[1:]):
        assert after["prev"] == before["req"]
        assert after["req"] != before["req"]
        assert after["static"] == before["static"]
    for d in digests:
        assert all(len(v) == 12 for v in d.values())


def test_prev_differs_when_an_earlier_entry_changed():
    before = vertex_usage.request_digests(_body(_history(2)))
    changed = _history(3)
    changed[1] = _call("grep", 99)          # an earlier turn rewritten
    after = vertex_usage.request_digests(_body(changed))
    assert after["prev"] != before["req"]


def test_prev_drops_one_entry_when_the_last_is_not_a_model_user_pair():
    one = vertex_usage.request_digests(_body([_user("task")]))
    two = vertex_usage.request_digests(_body([_user("task"), _user("more")]))
    assert two["prev"] == one["req"]


def test_static_changes_with_the_system_text_or_the_tools():
    base = vertex_usage.request_digests(_body(_history(1)))
    assert vertex_usage.request_digests(
        _body(_history(1), system="other"))["static"] != base["static"]
    assert vertex_usage.request_digests(
        _body(_history(1), tools=("grep", "read")))["static"] != base["static"]


def test_a_body_that_is_not_json_has_no_digests_and_never_raises():
    assert vertex_usage.request_digests(b"\xff not json") is None
    vertex_usage.note_request(_ctx(session="bad"), b"\xff not json")
    assert vertex_usage.take_request_digests("bad") is None


def test_the_line_carries_counts_and_digests_and_never_any_text():
    secret = "SECRET-FILE-CONTENTS-123"
    body = _body([_user(secret), _call("grep", 1), _result("grep", 1)],
                 system=secret)
    run = _warm(_Run(), 1_000, 25_000)
    vertex_usage.note_request(_ctx(), body)
    run.call(25_600, read=24_000)
    line = run.lines[-1]
    want = vertex_usage.request_digests(body)
    assert secret not in line and "sig1" not in line and "grep" not in line
    for part in ("call=3", "prompt=25600", "cache_read=24000",
                 "growth=+600", "judged=hit", "req=" + want["req"],
                 "prev=" + want["prev"], "static=" + want["static"]):
        assert part in line, (part, line)


def test_a_call_with_no_anchor_says_so_and_no_digests_when_none_were_sent():
    run = _Run().call(1_000, ctx=_ctx(model=CLAUDE, provider="anthropic"))
    assert "growth=none" in run.lines[0] and "req=" not in run.lines[0]


def test_the_digest_store_stays_bounded():
    for n in range(500):
        vertex_usage.note_request(_ctx(session="many-%d" % n),
                                  _body([_user("x")]))
    assert len(vertex_usage._DIGESTS) <= vertex_usage.DIGEST_KEEP
    assert vertex_usage.take_request_digests("many-499") is not None


# ===========================================================================
# The headless flag
# ===========================================================================

def test_builds_session_map_turns_the_relay_text_off(tmp_path):
    import headless_seat
    built = headless_seat.build(
        "x", "azure-reviewer-1", "k-test", str(tmp_path), read_only=True,
        provider="openai", base_url="https://example.invalid/openai/v1",
        seat="API-1", effort="high")
    ctxmap = built[0].compilation_config.session_context
    assert ctxmap["relay_enabled"] is False
    assert ctxmap["suppress_workspace_md"] is True
