"""Compaction slice C-1 (compact-budget): K2's arithmetic over an assembled
TurnContext, the provider-anchored count (C39), and the attachment rule (C14).

Spec: docs/superpowers/audits/2026-09-23/compaction/spec.md, K2 and ## Slices C-1.
Every model number below is read from the manifest on disk at test time
(capabilities/manifest_data.json), never typed from memory.
"""
from __future__ import annotations

import base64
import struct
import time

import pytest

from server.engine_rebuild import token_counter
from server.engine_rebuild.capabilities.manifest import load_manifest, match_manifest
from server.engine_rebuild.compaction import budget, images
from server.engine_rebuild.compaction.budget import (
    ModelLimits,
    ProviderAnchor,
    compute_budget,
    effective_threshold,
    estimate_prompt,
    measure_fixed,
    need,
    should_fire,
    validate_threshold,
)
from server.engine_rebuild.effort_system import EffortLevel
from server.engine_rebuild.model_router import ModelConfig, Provider
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.turn_handler import TurnContext


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _axes(model_id: str) -> dict:
    m = match_manifest(load_manifest(), model_id)
    assert m.exact, f"{model_id} has no exact manifest row on disk"
    return m.axes


def _limits(model_id: str, provider: str = "anthropic") -> ModelLimits:
    a = _axes(model_id)
    return ModelLimits(
        model_id=model_id, provider=provider,
        window=int(a["context_window"]), max_output=int(a["max_output_tokens"]),
        window_known=True, warnings=(),
    )


def _config(model_id="claude-fable-5-1", provider=Provider.ANTHROPIC,
            window=1_000_000, max_out=128_000) -> ModelConfig:
    return ModelConfig(
        model_id=model_id, provider=provider, max_output_tokens=max_out,
        supports_thinking=True, supports_vision=True, supports_effort=True,
        context_window=window,
    )


def _ctx(messages=(), system=("You are a helpful assistant.",), tools=(),
         config=None, thinking=None, effort=None) -> TurnContext:
    return TurnContext(
        messages=tuple(messages), system_blocks=tuple(system),
        enabled_tools=tuple(tools), model_config=config or _config(),
        thinking_spec=thinking or ThinkingSpec(mode=ThinkingMode.DISABLED),
        effort_level=effort,
    )


@pytest.fixture
def quarter_counter(monkeypatch):
    """A deterministic counter (len // 4) so FIXED is computable by hand.

    budget.py must call token_counter.count_text at call time (the same counter
    the bridge uses); patching it here proves that and makes the numbers exact.
    """
    def _count(text, model="x", *, filetype=None):
        return len(text) // 4 if text and text.strip() else 0
    monkeypatch.setattr(token_counter, "count_text", _count)
    return _count


def _user(text):
    return {"role": "user", "content": [{"type": "text", "text": text}]}


def _assistant(text):
    return {"role": "assistant", "content": [{"type": "text", "text": text}]}


def _png(w: int, h: int) -> bytes:
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + ihdr + b"\x00" * 4


def _image_part(raw: bytes, media="image/png"):
    return {"type": "image", "source": {"type": "base64", "media_type": media,
                                        "data": base64.b64encode(raw).decode()}}


# ---------------------------------------------------------------------------
# FIXED, FLOOR, NEED -- exact
# ---------------------------------------------------------------------------

TOOL_A = {"name": "read_file", "description": "Read a file.",
          "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}}}
TOOL_B = {"name": "grep", "description": "Search file contents.",
          "input_schema": {"type": "object", "properties": {"pattern": {"type": "string"}}}}


def test_budget_arithmetic_exact(quarter_counter):
    system = ("S" * 4000, "T" * 2000)           # 1000 + 500
    ctx = _ctx(system=system, tools=(TOOL_A, TOOL_B),
               messages=(_user("u" * 400), _assistant("a" * 800)))
    fixed = measure_fixed(ctx)
    tool_a = budget.tool_tokens(TOOL_A, "claude-fable-5-1")
    tool_b = budget.tool_tokens(TOOL_B, "claude-fable-5-1")
    assert tool_a == len(budget.canonical_tool_text(TOOL_A)) // 4
    assert fixed.system == 1500
    assert fixed.tools == tool_a + tool_b
    assert fixed.injected == 0
    assert fixed.total == 1500 + tool_a + tool_b

    b = compute_budget(_limits("claude-fable-5-1"), fixed.total)
    assert (b.reserve_out, b.reserve_sum, b.guard) == (20_000, 16_000, 32_000)
    assert b.floor == fixed.total + 20_000 + 16_000
    assert b.top == 1_000_000 - 16_000

    est = estimate_prompt(ctx, fixed, anchor=None)
    history = (4 + 100) + (4 + 200)              # overhead 4 per message
    assert est.source == "own"
    assert est.tokens == fixed.total + history
    assert need(est.tokens, b) == fixed.total + history + 20_000

    # Negative arm: change ONE tool schema; FIXED, FLOOR and NEED move by
    # exactly that tool's change in count, and nothing else moves.
    tool_b2 = dict(TOOL_B, description="Search file contents. " + "x" * 400)
    ctx2 = _ctx(system=system, tools=(TOOL_A, tool_b2), messages=ctx.messages)
    fixed2 = measure_fixed(ctx2)
    delta = budget.tool_tokens(tool_b2, "claude-fable-5-1") - tool_b
    assert delta > 0
    assert fixed2.total - fixed.total == delta
    b2 = compute_budget(_limits("claude-fable-5-1"), fixed2.total)
    assert b2.floor - b.floor == delta
    assert need(estimate_prompt(ctx2, fixed2, None).tokens, b2) - need(est.tokens, b) == delta


def test_measure_fixed_uses_the_bridge_counter():
    """With the real counter, FIXED is the sum of token_counter.count_text
    over the same pieces (the counter the bridge sends by), not a private one."""
    ctx = _ctx(system=("alpha beta gamma " * 50, "delta"), tools=(TOOL_A,))
    fixed = measure_fixed(ctx)
    model = ctx.model_config.model_id
    assert fixed.system == sum(token_counter.count_text(s, model) for s in ctx.system_blocks)
    assert fixed.tools == token_counter.count_text(
        budget.canonical_tool_text(TOOL_A), model, filetype="json")


def test_injected_parts_counted_in_fixed(quarter_counter):
    ctx = _ctx(system=("S" * 400,))
    base = measure_fixed(ctx)
    with_inj = measure_fixed(ctx, injected=("I" * 800, {"type": "text", "text": "J" * 40}))
    assert with_inj.injected == 200 + 10
    assert with_inj.total == base.total + 210


def test_injected_context_rebuilt_after_compaction(quarter_counter):
    """B24: FIXED is measured on whatever context is assembled NOW; history
    does not move it, and a rebuilt system prompt that gained an injected
    listing does."""
    long_history = tuple(_user("h" * 4000) for _ in range(10))
    before = measure_fixed(_ctx(system=("S" * 400,), messages=long_history))
    after = measure_fixed(_ctx(system=("S" * 400,), messages=(_user("summary"),)))
    assert before == after
    grown = measure_fixed(_ctx(system=("S" * 400, "SKILLS " + "k" * 393)))
    assert grown.total == before.total + 100


# ---------------------------------------------------------------------------
# K2 bounds, defaults, reserves
# ---------------------------------------------------------------------------

def test_k2_bounds():
    b = compute_budget(_limits("claude-fable-5-1"), 5_000)
    tok = lambda v: {"unit": "tokens", "value": v}
    assert not validate_threshold(tok(b.floor - 1), b).ok
    assert "cannot start below" in validate_threshold(tok(b.floor - 1), b).reason
    assert validate_threshold(tok(b.floor), b).ok
    assert validate_threshold(tok(b.window - b.reserve_sum), b).ok
    r = validate_threshold(tok(b.window - b.reserve_sum + 1), b)
    assert not r.ok and "summary" in r.reason
    # percent: 50 % of 1M is 500,000 tokens (the LA's example), accepted
    ok = validate_threshold({"unit": "percent", "value": 50}, b)
    assert ok.ok and ok.tokens == 500_000


@pytest.mark.parametrize("bad", [
    None, {}, {"unit": "tokens"}, {"unit": "bytes", "value": 5},
    {"unit": "tokens", "value": True}, {"unit": "tokens", "value": "500"},
    {"unit": "tokens", "value": float("nan")}, {"unit": "tokens", "value": float("inf")},
    {"unit": "percent", "value": 0}, {"unit": "percent", "value": 101},
    {"unit": "percent", "value": -5},
])
def test_threshold_malformed_is_refused_in_words(bad):
    b = compute_budget(_limits("claude-fable-5-1"), 5_000)
    r = validate_threshold(bad, b)
    assert not r.ok and r.reason and r.tokens is None


def test_default_threshold_worked_examples():
    # Fable 5.1 as on disk: 1,000,000 / 128,000
    fable = compute_budget(_limits("claude-fable-5-1"), 0)
    assert (fable.reserve_out, fable.reserve_sum, fable.guard) == (20_000, 16_000, 32_000)
    assert fable.default_threshold == 932_000
    assert round(100 * fable.default_threshold / fable.window) == 93
    # Sonnet 5 as on disk: 128,000 / 8,192
    sonnet = compute_budget(_limits("claude-sonnet-5"), 0)
    assert (sonnet.reserve_out, sonnet.reserve_sum, sonnet.guard) == (8_192, 8_192, 8_000)
    assert sonnet.default_threshold == 103_616
    assert round(100 * sonnet.default_threshold / sonnet.window) == 81
    # "A 32k local model (8,192)": the spec's numbers are for a 32,000 window
    local = ModelLimits("llama-local", "ollama", 32_000, 8_192, True, ())
    small = compute_budget(local, 0)
    assert (small.reserve_out, small.reserve_sum, small.guard) == (8_192, 3_200, 8_000)
    assert small.default_threshold == 12_608
    # "... or FLOOR if that is higher": FIXED of 5,000 puts FLOOR at 16,392
    heavy = compute_budget(local, 5_000)
    assert heavy.floor == 16_392 and heavy.default_threshold == 16_392


def test_reserve_sum_default_per_model():
    assert budget.reserve_sum(1_000_000, 128_000) == 16_000       # the 16k cap
    assert budget.reserve_sum(128_000, 8_192) == 8_192            # max output
    assert budget.reserve_sum(32_000, 8_192) == 3_200             # 10 % of window
    assert budget.reserve_sum(8_192, 4_096) == 2_000              # never below 2,000
    assert budget.reserve_sum(200_000, 1_024) == 2_000            # tiny cap -> floor
    assert budget.reserve_out(128_000) == 20_000 and budget.reserve_out(8_192) == 8_192
    # the user's summary reserve (More options) replaces the default; min 2,000
    b = compute_budget(_limits("claude-fable-5-1"), 1_000, summary_reserve=40_000)
    base = compute_budget(_limits("claude-fable-5-1"), 1_000)
    assert b.reserve_sum == 40_000 and b.floor == base.floor + 24_000
    assert b.top == base.top - 24_000
    with pytest.raises(ValueError):
        compute_budget(_limits("claude-fable-5-1"), 1_000, summary_reserve=1_999)


def test_budget_that_cannot_fit_is_flagged_not_crashed():
    """FIXED so large that FLOOR passes the top: no valid trigger exists;
    the budget says so (E9 is refused by the engine in C-4b)."""
    local = ModelLimits("llama-local", "ollama", 32_000, 8_192, True, ())
    b = compute_budget(local, 25_000)
    assert not b.fits
    r = validate_threshold({"unit": "tokens", "value": b.floor}, b)
    assert not r.ok and "no room" in r.reason
    assert compute_budget(local, 0).fits


def test_warn_mark_default_and_bounds():
    assert budget.warn_mark(100_000) == 90_000
    assert budget.warn_mark(100_000, 50) == 50_000
    with pytest.raises(ValueError):
        budget.warn_mark(100_000, 100)
    with pytest.raises(ValueError):
        budget.warn_mark(100_000, 49)


def test_should_fire_at_threshold_not_below():
    assert should_fire(600_000, 600_000)
    assert not should_fire(599_999, 600_000)


# ---------------------------------------------------------------------------
# E1 -- model switch; E8 -- unknown window
# ---------------------------------------------------------------------------

def test_e1_model_switch_recomputes_and_raises_threshold_to_floor():
    fixed = 3_000
    sonnet = compute_budget(_limits("claude-sonnet-5"), fixed)
    fable = compute_budget(_limits("claude-fable-5-1"), fixed)
    typed = {"unit": "tokens", "value": 25_000}
    assert validate_threshold(typed, sonnet).ok            # valid on Sonnet 5
    e = effective_threshold(typed, fable)                  # switched to Fable 5.1
    assert e.tokens == fable.floor and e.source == "raised_to_floor"
    assert "raised" in e.note
    # the other direction: 500,000 on Fable is above Sonnet 5's top
    e2 = effective_threshold({"unit": "tokens", "value": 500_000}, sonnet)
    assert e2.tokens == sonnet.top and e2.source == "lowered_to_top"
    # a percent follows the new window
    assert effective_threshold({"unit": "percent", "value": 60}, fable).tokens == 600_000
    assert effective_threshold({"unit": "percent", "value": 60}, sonnet).tokens == 76_800
    # negative arm: unchanged model leaves a valid threshold alone
    e3 = effective_threshold(typed, sonnet)
    assert e3.tokens == 25_000 and e3.source == "user" and e3.note is None
    # no setting -> K2's default
    e4 = effective_threshold(None, fable)
    assert e4.tokens == fable.default_threshold and e4.source == "default"


def test_e8_unknown_window_conservative_and_warns():
    from server.engine_rebuild.capabilities.resolver import resolve
    unknown = budget.limits_from_profile(
        resolve("zz-unknown-local-model-9", {"provider": "ollama"}), provider="ollama")
    assert unknown.window == budget.E8_UNKNOWN_WINDOW == 32_768
    assert not unknown.window_known
    assert unknown.warnings and "unknown" in unknown.warnings[0]
    assert compute_budget(unknown, 0).warnings == unknown.warnings
    # negative arm: a manifest model keeps its window and warns nothing
    known = budget.limits_from_profile(resolve("claude-fable-5-1", {}), provider="anthropic")
    assert known.window == _axes("claude-fable-5-1")["context_window"]
    assert known.window_known and known.warnings == ()
    # the roster override (a USER-layer window) is honoured, no warning
    over = budget.limits_from_profile(resolve(
        "zz-unknown-local-model-9",
        {"provider": "ollama", "capability_overrides": {"context_window": 65_536}}),
        provider="ollama")
    assert over.window == 65_536 and over.window_known and over.warnings == ()


def test_model_limits_reads_the_resolver():
    lim = budget.model_limits("claude-sonnet-5")
    a = _axes("claude-sonnet-5")
    assert (lim.window, lim.max_output) == (a["context_window"], a["max_output_tokens"])
    assert lim.provider == "anthropic"


# ---------------------------------------------------------------------------
# C39 / B1 / B9 -- the provider-anchored count; E18
# ---------------------------------------------------------------------------

def _history(n):
    msgs = []
    for i in range(n):
        msgs.append(_user(f"question {i} " + "q" * 396))
        msgs.append(_assistant(f"answer {i} " + "a" * 796))
    return msgs


def test_threshold_uses_provider_reported_plus_delta(quarter_counter):
    msgs = _history(5)                                 # 10 messages
    ctx = _ctx(messages=msgs)
    fixed = measure_fixed(ctx)
    anchor = ProviderAnchor(prompt_tokens=500_000, message_count=10,
                            fixed_tokens=fixed.total, model_id="claude-fable-5-1", stale=False)
    # no messages appended: the provider's figure stands exactly
    est0 = estimate_prompt(ctx, fixed, anchor)
    assert est0.source == "provider" and est0.tokens == 500_000
    # two appended: the figure plus the padded (x 4/3, rounded up) delta
    more = msgs + [_user("n" * 400), _assistant("m" * 400)]
    ctx2 = _ctx(messages=more)
    delta = budget.count_history(more[10:], "claude-fable-5-1", "anthropic")
    assert delta == 2 * (4 + 100)
    est = estimate_prompt(ctx2, measure_fixed(ctx2), anchor)
    assert est.tokens == 500_000 + -(-delta * 4 // 3)
    # negative arm: our own count is NOT used when the anchor is valid
    assert est.own_tokens != est.tokens
    # a grown system prompt adds its own difference, unpadded
    ctx3 = _ctx(messages=more, system=("You are a helpful assistant.", "Z" * 4000))
    est3 = estimate_prompt(ctx3, measure_fixed(ctx3), anchor)
    assert est3.tokens == est.tokens + 1000


def test_anchor_ignored_for_another_model_or_shorter_history(quarter_counter):
    msgs = _history(5)
    ctx = _ctx(messages=msgs)
    fixed = measure_fixed(ctx)
    other = ProviderAnchor(500_000, 10, fixed.total, "claude-sonnet-5", False)
    assert estimate_prompt(ctx, fixed, other).source == "own"       # E1: tokenizer changed
    longer = ProviderAnchor(500_000, 12, fixed.total, "claude-fable-5-1", False)
    assert estimate_prompt(ctx, fixed, longer).source == "own"      # history shrank
    unknown_fixed = ProviderAnchor(500_000, 10, None, "claude-fable-5-1", False)
    assert estimate_prompt(ctx, fixed, unknown_fixed).tokens == 500_000


def test_no_recompact_on_stale_provider_count(quarter_counter):
    """B9: right after a compaction the old provider figure (large) is stale;
    the estimate stands, so the gate does not fire again on the old number."""
    ctx = _ctx(messages=(_user("summary " * 50), _user("next")))
    fixed = measure_fixed(ctx)
    b = compute_budget(_limits("claude-fable-5-1"), fixed.total)
    old = ProviderAnchor(950_000, 2, fixed.total, "claude-fable-5-1", stale=True)
    est = estimate_prompt(ctx, fixed, old)
    assert est.source == "own"
    assert not should_fire(need(est.tokens, b), b.default_threshold)
    # negative arm: the same figure NOT stale would fire
    fresh = ProviderAnchor(950_000, 2, fixed.total, "claude-fable-5-1", stale=False)
    assert should_fire(need(estimate_prompt(ctx, fixed, fresh).tokens, b), b.default_threshold)


def test_e18_disagreement_over_10pct_is_noted_on_view(quarter_counter, caplog):
    msgs = _history(5)
    ctx = _ctx(messages=msgs)
    fixed = measure_fixed(ctx)
    own = estimate_prompt(ctx, fixed, None).tokens
    far = ProviderAnchor(int(own * 1.25), 10, fixed.total, "claude-fable-5-1", False)
    with caplog.at_level("INFO", logger=budget.__name__):
        est = estimate_prompt(ctx, fixed, far)
    assert est.note and "apart" in est.note and est.disagreement > 0.10
    assert est.tokens == far.prompt_tokens               # a note, never a gate
    assert any("disagree" in r.getMessage() for r in caplog.records)
    # negative arm: under 10 % is silent
    near = ProviderAnchor(int(own * 1.05), 10, fixed.total, "claude-fable-5-1", False)
    quiet = estimate_prompt(ctx, fixed, near)
    assert quiet.note is None and quiet.disagreement < 0.10


# ---------------------------------------------------------------------------
# C14 -- attachments counted by the provider's rule
# ---------------------------------------------------------------------------

def test_c14_image_counted_by_provider_rule():
    part = _image_part(_png(1000, 1000))
    # Anthropic: ceil(w/28) * ceil(h/28), at most 4,784 (vision page, 2026-09-25)
    assert budget.image_part_tokens(part, "anthropic") == 36 * 36 == 1296
    # Gemini: 768 px tiles at 258 each (tokens page)
    assert budget.image_part_tokens(part, "google") == 4 * 258
    # OpenAI: the larger of its patch rule (x1.2) and its tile rule (85 + 170/tile)
    assert budget.image_part_tokens(part, "openai") == 1229
    # small images
    small = _image_part(_png(200, 200))
    assert budget.image_part_tokens(small, "anthropic") == 64
    assert budget.image_part_tokens(small, "google") == 258
    assert budget.image_part_tokens(small, "openai") == 85 + 170   # tile rule wins
    # Anthropic's cap
    huge = _image_part(_png(8000, 8000))
    assert budget.image_part_tokens(huge, "anthropic") == 4_784
    # negative arm: none of these is the flat 2,000 the old counter charges
    msgs = [{"role": "user", "content": [part]}]
    assert token_counter.count_messages(msgs, "claude-fable-5-1") == 4 + 2_000
    assert budget.count_history(msgs, "claude-fable-5-1", "anthropic") == 4 + 1296


def test_c14_unknown_dimensions_use_the_conservative_ceiling():
    url_part = {"type": "image_url", "image_url": {"url": "https://example.test/a.png"}}
    assert budget.image_part_tokens(url_part, "anthropic") == budget.UNKNOWN_IMAGE_TOKENS
    junk = {"type": "image", "source": {"type": "base64", "data": "!!!not-base64"}}
    assert budget.image_part_tokens(junk, "google") == budget.UNKNOWN_IMAGE_TOKENS
    assert budget.UNKNOWN_IMAGE_TOKENS >= 4_784


def test_c14_image_formats_and_nesting():
    # JPEG SOF0 after an APP0 segment
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00" + b"\x00" * 9
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, 600, 800, 1) + b"\x00" * 3
    jpeg = b"\xff\xd8" + app0 + sof
    assert budget.image_dimensions(jpeg) == (800, 600)
    gif = b"GIF89a" + struct.pack("<HH", 320, 240) + b"\x00" * 6
    assert budget.image_dimensions(gif) == (320, 240)
    vp8x = b"RIFF" + b"\x00" * 4 + b"WEBPVP8X" + struct.pack("<I", 10) + b"\x00" * 4 \
        + (639).to_bytes(3, "little") + (479).to_bytes(3, "little")
    assert budget.image_dimensions(vp8x) == (640, 480)
    assert budget.image_dimensions(b"not an image") is None
    # a data URL in the OpenAI-compat shape
    url = "data:image/png;base64," + base64.b64encode(_png(1000, 1000)).decode()
    assert budget.image_part_tokens({"type": "image_url", "image_url": {"url": url}},
                                    "anthropic") == 1296
    # an image inside a tool_result (a screenshot) is counted, not dropped
    tr = {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1",
                                       "content": [{"type": "text", "text": "shot"},
                                                   _image_part(_png(1000, 1000))]}]}
    assert budget.count_history([tr], "claude-fable-5-1", "anthropic") >= 1296


def test_c14_huge_image_reads_only_its_header(monkeypatch):
    """A 20 MB pasted screenshot is sized from its header, never decoded whole."""
    part = _image_part(_png(3000, 2000) + bytes(15 * 1024 * 1024))
    seen = []
    real = images.base64.b64decode
    monkeypatch.setattr(images.base64, "b64decode",
                        lambda data, *a, **k: seen.append(len(data)) or real(data, *a, **k))
    assert budget.image_part_tokens(part, "anthropic") == images.ANTHROPIC_MAX_VISUAL_TOKENS == 4_784
    assert seen and max(seen) <= 262_144 < len(part["source"]["data"])


def test_e8_zero_or_missing_window_override_is_unknown():
    from server.engine_rebuild.capabilities.profile import Layer
    from types import SimpleNamespace
    prof = SimpleNamespace(model_id="m", routing_provider="ollama", context_window=0,
                           max_output_tokens=0, provenance={"context_window": Layer.USER})
    lim = budget.limits_from_profile(prof)
    assert lim.window == 32_768 and not lim.window_known and lim.max_output == 1
    b = compute_budget(lim, 0)
    assert b.fits and b.reserve_out == 1 and b.reserve_sum == 2_000


def test_c14_rule_family_follows_the_provider():
    assert budget.image_rule_family("anthropic", "claude-fable-5-1") == "anthropic"
    assert budget.image_rule_family("bedrock", "arn:aws:bedrock:x") == "anthropic"
    assert budget.image_rule_family("vertex", "publishers/anthropic/models/claude-x") == "anthropic"
    assert budget.image_rule_family("vertex", "publishers/google/models/gemini-x") == "google"
    assert budget.image_rule_family("openai", "gpt-5.5") == "openai"
    # no published rule -> the most conservative documented one
    assert budget.image_rule_family("ollama", "llava") == "conservative"
    part = _image_part(_png(1000, 1000))
    assert budget.image_part_tokens(part, "conservative") == max(
        budget.image_part_tokens(part, f) for f in ("anthropic", "google", "openai"))


def test_count_history_matches_token_counter_on_text():
    msgs = _history(3) + [{"role": "user", "content": "plain string content"}]
    assert budget.count_history(msgs, "claude-fable-5-1", "anthropic") == \
        token_counter.count_messages(msgs, "claude-fable-5-1")


# ---------------------------------------------------------------------------
# C8 -- the one vendor invalidation table, one notice
# ---------------------------------------------------------------------------

def test_c8_thinking_change_notice_once():
    before = budget.cache_key_inputs(_ctx(tools=(TOOL_A,)))
    after = budget.cache_key_inputs(_ctx(
        tools=(TOOL_A,), thinking=ThinkingSpec(mode=ThinkingMode.ADAPTIVE)))
    assert budget.cache_invalidation(before, after) == ("messages",)
    n1 = budget.cache_change_notice(before, after, last_noticed=None)
    assert n1.text and "cache" in n1.text
    # the same change again: silent
    n2 = budget.cache_change_notice(before, after, last_noticed=n1.fingerprint)
    assert n2.text is None
    # negative arm: no change, no notice
    assert budget.cache_change_notice(before, before, last_noticed=None).text is None
    # the hierarchy: tools -> system -> messages
    t = budget.cache_key_inputs(_ctx(tools=(TOOL_A, TOOL_B)))
    assert budget.cache_invalidation(before, t) == ("tools", "system", "messages")
    s = budget.cache_key_inputs(_ctx(tools=(TOOL_A,), system=("changed",)))
    assert budget.cache_invalidation(before, s) == ("system", "messages")
    e = budget.cache_key_inputs(_ctx(tools=(TOOL_A,), effort=EffortLevel.HIGH))
    assert budget.cache_invalidation(before, e) == ("messages",)
    img = budget.cache_key_inputs(_ctx(tools=(TOOL_A,),
                                       messages=(_user("x"), {"role": "user", "content": [
                                           _image_part(_png(10, 10))]})))
    assert budget.cache_invalidation(before, img) == ("messages",)
    # a provider that does not cache says nothing
    assert budget.cache_change_notice(before, after, None, caches=False).text is None


# ---------------------------------------------------------------------------
# Cost -- ADR-126 guard shape (normalised ratio, wall-clock capped)
# ---------------------------------------------------------------------------

def test_measure_fixed_is_linear():
    sizes = (32_000, 64_000, 128_000)
    word = "compaction keeps the chat going past the window, "
    started = time.perf_counter()

    def ctx_of(n):
        text = (word * (n // len(word) + 1))[:n]
        half = n // 2
        tool = {"name": "t", "description": text[half:], "input_schema": {"type": "object"}}
        return _ctx(system=(text[:half],), tools=(tool,))

    measure_fixed(ctx_of(1_000))                    # warm the encoder
    timings = []
    for n in sizes:
        c = ctx_of(n)
        best = float("inf")
        for _ in range(5):
            t0 = time.perf_counter()
            measure_fixed(c)
            best = min(best, time.perf_counter() - t0)
            assert time.perf_counter() - started < 60, "guard hit its 60 s ceiling"
        timings.append(best)
    ratios = [(timings[i + 1] / timings[i]) / 2.0 for i in range(len(sizes) - 1)]
    assert max(ratios) <= 1.3, f"normalised ratios {ratios} over timings {timings}"
