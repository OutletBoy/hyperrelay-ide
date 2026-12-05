"""Compaction budget -- K2's arithmetic over an assembled TurnContext.

Pure functions: nothing here calls a provider, reads a key or writes a file.
The engine (C-4b) calls these before every provider call; the Context view
(C-7) and the settings Trigger row (C-8) show the same numbers.

The arithmetic (spec K2)::

    WINDOW       the model's context window (32,768 with a warning when unknown, E8)
    FIXED        system blocks + tool schemas + injected parts, counted with the
                 same counter the bridge's figures use (token_counter)
    RESERVE_OUT  min(max output, 20,000)
    RESERVE_SUM  min(max output, 16,000, 10 % of WINDOW), never below 2,000
    FLOOR        FIXED + RESERVE_OUT + RESERVE_SUM
    NEED         FIXED + HISTORY + RESERVE_OUT
    THRESHOLD    user-set in tokens or percent; allowed [FLOOR, WINDOW - RESERVE_SUM]
    DEFAULT      WINDOW - RESERVE_SUM - RESERVE_OUT - GUARD, never below FLOOR,
                 GUARD = clamp(5 % of WINDOW, 8,000, 32,000)
    FIRE         NEED >= THRESHOLD

Neither reserve is sent on the wire; they are room left, not request fields.

The prompt size prefers the provider's own last reported figure plus a padded
estimate of what was appended since (C39); our own count is the fallback
when there is no figure, the figure is stale (right after a compaction, B9),
the chat's model changed, or the history got shorter than the figure covers.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from server.engine_rebuild import token_counter
from server.engine_rebuild.compaction.images import (  # noqa: F401 -- budget's image API
    IMAGE_RULE_FAMILIES,
    UNKNOWN_IMAGE_TOKENS,
    image_dimensions,
    image_part_tokens,
    image_rule_family,
    image_tokens,
)

_log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants (K2, E8, E18, B33)
# ---------------------------------------------------------------------------

E8_UNKNOWN_WINDOW = 32_768
RESERVE_OUT_CAP = 20_000
RESERVE_SUM_CAP = 16_000
RESERVE_SUM_MIN = 2_000
GUARD_MIN = 8_000
GUARD_MAX = 32_000
WARN_AT_DEFAULT_PERCENT = 90
WARN_AT_MIN_PERCENT = 50
WARN_AT_MAX_PERCENT = 99
DISAGREEMENT_NOTE_RATIO = 0.10
# The appended-since-the-provider's-figure estimate is padded by a third (B33).
_PAD_NUM, _PAD_DEN = 4, 3
# Mirrors token_counter's per-message overhead so a text-only history counts
# exactly as count_messages counts it (test_count_history_matches_token_counter_on_text).
_MESSAGE_OVERHEAD = 4

THRESHOLD_UNITS = ("tokens", "percent")

# Layers of the capability resolver that mean "nobody told us this window".
_UNKNOWN_WINDOW_LAYERS = frozenset({"floor", "unverified"})


# ---------------------------------------------------------------------------
# Model limits (WINDOW, max output; E8)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ModelLimits:
    model_id: str
    provider: str
    window: int
    max_output: int
    window_known: bool
    warnings: tuple[str, ...] = ()


def limits_from_profile(profile: Any, provider: str | None = None) -> ModelLimits:
    """Read WINDOW and max output from a resolved CapabilityProfile.

    E8: a window that only the resolver's generic floor supplied (no roster
    override, no live data, no manifest row) is unknown; the budget plans for
    32,768 tokens and says so. A roster override (the USER layer) counts as
    known.
    """
    prov = getattr(profile, "provenance", {}) or {}
    layer = prov.get("context_window")
    layer_name = getattr(layer, "value", layer)
    window = int(getattr(profile, "context_window", 0) or 0)
    known = layer_name is not None and layer_name not in _UNKNOWN_WINDOW_LAYERS and window > 0
    warnings: tuple[str, ...] = ()
    if not known:
        window = E8_UNKNOWN_WINDOW
        warnings = (
            f"This model's context window is unknown, so compaction plans for "
            f"{E8_UNKNOWN_WINDOW:,} tokens. Set the real window in the model's "
            f"roster entry to use all of it.",
        )
    max_output = max(1, int(getattr(profile, "max_output_tokens", 0) or 0))
    return ModelLimits(
        model_id=str(getattr(profile, "model_id", "")),
        provider=provider or str(getattr(profile, "routing_provider", "") or "unknown"),
        window=window, max_output=max_output, window_known=known, warnings=warnings,
    )


def model_limits(model_id: str, record: Mapping[str, Any] | None = None) -> ModelLimits:
    """Resolve *model_id* (and its roster record) through the capability resolver."""
    from server.engine_rebuild.capabilities.resolver import resolve

    rec = dict(record or {})
    profile = resolve(model_id, rec)
    provider = str(rec.get("provider") or profile.routing_provider or "unknown")
    return limits_from_profile(profile, provider=provider)


def reserve_out(max_output: int) -> int:
    return max(1, min(int(max_output), RESERVE_OUT_CAP))


def reserve_sum(window: int, max_output: int) -> int:
    return max(RESERVE_SUM_MIN, min(int(max_output), RESERVE_SUM_CAP, int(window) // 10))


def guard(window: int) -> int:
    return max(GUARD_MIN, min(int(window) // 20, GUARD_MAX))


# ---------------------------------------------------------------------------
# FIXED
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class FixedCount:
    system: int
    tools: int
    injected: int

    @property
    def total(self) -> int:
        return self.system + self.tools + self.injected


def canonical_tool_text(tool: Mapping[str, Any]) -> str:
    """One stable serialisation per tool schema, so a count is repeatable."""
    return json.dumps(tool, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      default=str)


def tool_tokens(tool: Mapping[str, Any], model: str) -> int:
    return token_counter.count_text(canonical_tool_text(tool), model, filetype="json")


def _injected_tokens(item: Any, model: str, rule: str) -> int:
    if isinstance(item, str):
        return token_counter.count_text(item, model)
    if isinstance(item, Mapping):
        if item.get("type") in ("image", "image_url"):
            return image_part_tokens(item, rule)
        text = item.get("text")
        if isinstance(text, str):
            return token_counter.count_text(text, model)
        return token_counter.count_text(json.dumps(item, sort_keys=True, default=str), model)
    return 0


def measure_fixed(context: Any, injected: Iterable[Any] = ()) -> FixedCount:
    """FIXED for *context*: its system blocks, its tool schemas, and any
    injected parts the caller carries outside ``system_blocks`` (strings or
    content parts). Each piece is counted on its own so a change to one tool
    moves FIXED by exactly that tool's change (the negative arm of the
    arithmetic test)."""
    cfg = context.model_config
    model = cfg.model_id
    rule = image_rule_family(_provider_value(cfg.provider), model)
    system = sum(token_counter.count_text(b, model) for b in context.system_blocks if b)
    tools = sum(tool_tokens(t, model) for t in context.enabled_tools)
    inj = sum(_injected_tokens(i, model, rule) for i in injected)
    return FixedCount(system=system, tools=tools, injected=inj)


def _provider_value(provider: Any) -> str:
    return str(getattr(provider, "value", provider) or "unknown")


# ---------------------------------------------------------------------------
# The budget and the threshold
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Budget:
    window: int
    window_known: bool
    max_output: int
    fixed: int
    reserve_out: int
    reserve_sum: int
    guard: int
    floor: int
    top: int
    default_threshold: int
    fits: bool
    warnings: tuple[str, ...] = ()


def compute_budget(limits: ModelLimits, fixed: int,
                   summary_reserve: int | None = None) -> Budget:
    """K2 for one chat on one model. *summary_reserve* is the user's More
    options value (min 2,000); ``None`` uses the formula."""
    if isinstance(fixed, bool) or not isinstance(fixed, int) or fixed < 0:
        raise ValueError(f"fixed must be a non-negative int, got {fixed!r}")
    window = int(limits.window)
    r_out = reserve_out(limits.max_output)
    if summary_reserve is None:
        r_sum = reserve_sum(window, limits.max_output)
    else:
        if isinstance(summary_reserve, bool) or not isinstance(summary_reserve, int):
            raise ValueError(f"summary reserve must be an int, got {summary_reserve!r}")
        if summary_reserve < RESERVE_SUM_MIN:
            raise ValueError(
                f"summary reserve must be at least {RESERVE_SUM_MIN:,} tokens, got {summary_reserve:,}")
        r_sum = summary_reserve
    g = guard(window)
    floor = fixed + r_out + r_sum
    top = window - r_sum
    default = max(window - r_sum - r_out - g, floor)
    return Budget(
        window=window, window_known=limits.window_known, max_output=int(limits.max_output),
        fixed=fixed, reserve_out=r_out, reserve_sum=r_sum, guard=g, floor=floor, top=top,
        default_threshold=default, fits=floor <= top, warnings=tuple(limits.warnings),
    )


def threshold_bounds(b: Budget) -> tuple[int, int]:
    return b.floor, b.top


@dataclass(frozen=True)
class ThresholdCheck:
    ok: bool
    tokens: int | None
    reason: str | None = None


def _setting_tokens(setting: Any, window: int) -> tuple[int | None, str | None]:
    """Parse ``{"unit": "tokens"|"percent", "value": n}`` into tokens."""
    if not isinstance(setting, Mapping):
        return None, "The trigger must be a number of tokens or a percent of the window."
    unit, value = setting.get("unit"), setting.get("value")
    if unit not in THRESHOLD_UNITS:
        return None, "The trigger's unit must be tokens or percent."
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None, "The trigger must be a number."
    if unit == "percent":
        if not 0 < value <= 100:
            return None, "A percent trigger must be above 0 and at most 100."
        return int(window * value / 100), None
    return int(value), None


def validate_threshold(setting: Any, b: Budget) -> ThresholdCheck:
    """The Save check for the Trigger row: refused with the reason in words."""
    tokens, err = _setting_tokens(setting, b.window)
    if err is not None:
        return ThresholdCheck(False, None, err)
    if not b.fits:
        return ThresholdCheck(False, tokens, (
            f"The system prompt, tools and injected context already take {b.fixed:,} "
            f"tokens, which leaves no room for a trigger in this model's "
            f"{b.window:,}-token window."))
    if tokens < b.floor:
        return ThresholdCheck(False, tokens, (
            f"The system prompt, tools and injected context already take {b.fixed:,} "
            f"tokens for this chat. Compaction cannot start below {b.floor:,}."))
    if tokens > b.top:
        return ThresholdCheck(False, tokens, (
            f"The trigger can be at most {b.top:,} tokens: the rest of the window "
            f"is kept for the summary."))
    return ThresholdCheck(True, tokens, None)


@dataclass(frozen=True)
class EffectiveThreshold:
    tokens: int
    source: str          # "default" | "user" | "raised_to_floor" | "lowered_to_top"
    note: str | None = None


def effective_threshold(setting: Any, b: Budget) -> EffectiveThreshold:
    """The threshold the engine uses NOW (E1: recomputed on every model).

    A saved value that the current model's bounds exclude is moved to the
    nearest bound with a note, never refused mid-chat; a malformed or absent
    setting uses K2's default."""
    if setting is None:
        return EffectiveThreshold(b.default_threshold, "default")
    tokens, err = _setting_tokens(setting, b.window)
    if err is not None:
        return EffectiveThreshold(b.default_threshold, "default",
                                  f"The saved trigger could not be read ({err}); the default is used.")
    if tokens < b.floor:
        return EffectiveThreshold(b.floor, "raised_to_floor", (
            f"The trigger was raised to {b.floor:,} tokens: this model needs that "
            f"much for the fixed context and the reserves."))
    if tokens > b.top and b.fits:
        return EffectiveThreshold(b.top, "lowered_to_top", (
            f"The trigger was lowered to {b.top:,} tokens to fit this model's "
            f"{b.window:,}-token window."))
    return EffectiveThreshold(tokens, "user")


def warn_mark(threshold: int, warn_at_percent: int = WARN_AT_DEFAULT_PERCENT) -> int:
    if isinstance(warn_at_percent, bool) or not (
            WARN_AT_MIN_PERCENT <= warn_at_percent <= WARN_AT_MAX_PERCENT):
        raise ValueError(
            f"warn-at must be {WARN_AT_MIN_PERCENT}-{WARN_AT_MAX_PERCENT} %, got {warn_at_percent!r}")
    return int(threshold) * int(warn_at_percent) // 100


def need(prompt_tokens: int, b: Budget) -> int:
    return int(prompt_tokens) + b.reserve_out


def should_fire(need_tokens: int, threshold: int) -> bool:
    return need_tokens >= threshold


# ---------------------------------------------------------------------------
# HISTORY and the provider-anchored estimate (C39, B1, B9, E18)
# ---------------------------------------------------------------------------

def _split_images(content: Any, rule: str) -> tuple[Any, int]:
    """Content with image parts removed (and tool_result lists flattened to
    their text), plus the images' tokens by *rule*."""
    if not isinstance(content, list):
        return content, 0
    kept: list[Any] = []
    img = 0
    for part in content:
        if not isinstance(part, Mapping):
            kept.append(part)
            continue
        ptype = part.get("type")
        if ptype in ("image", "image_url"):
            img += image_part_tokens(part, rule)
        elif ptype == "tool_result" and isinstance(part.get("content"), list):
            texts: list[str] = []
            for inner in part["content"]:
                if not isinstance(inner, Mapping):
                    continue
                if inner.get("type") in ("image", "image_url"):
                    img += image_part_tokens(inner, rule)
                elif isinstance(inner.get("text"), str):
                    texts.append(inner["text"])
            kept.append(dict(part, content="\n".join(texts)))
        else:
            kept.append(part)
    return kept, img


def count_history(messages: Iterable[Mapping[str, Any]], model: str, provider: str) -> int:
    """HISTORY with the same counter as token_counter.count_messages, except
    that images are counted by the provider's own rule (C14) and images
    inside a tool_result are counted instead of dropped."""
    rule = image_rule_family(provider, model)
    total = 0
    for msg in messages:
        content, img = _split_images(msg.get("content", ""), rule)
        total += token_counter.count_messages([dict(msg, content=content)], model) if content \
            else _MESSAGE_OVERHEAD
        total += img
    return total


@dataclass(frozen=True)
class ProviderAnchor:
    """The provider's last reported prompt size for this chat.

    prompt_tokens  -- the whole prompt as the provider billed it (input plus
                      cache read plus cache write), taken by the caller from
                      the bridge's usage record
    message_count  -- how many history messages that request carried
    fixed_tokens   -- FIXED as we measured it for that request (None = unknown)
    model_id       -- the model that counted it
    stale          -- True from a compaction until the next real response
    """
    prompt_tokens: int
    message_count: int
    fixed_tokens: int | None
    model_id: str
    stale: bool = False


@dataclass(frozen=True)
class PromptEstimate:
    tokens: int                      # FIXED + HISTORY, the figure the gate uses
    source: str                      # "provider" | "own"
    own_tokens: int                  # our own count, always computed
    anchored_tokens: int | None = None
    disagreement: float | None = None
    note: str | None = None          # E18, shown on the Context view


def _anchor_usable(anchor: ProviderAnchor | None, model: str, n_messages: int) -> bool:
    return (anchor is not None and not anchor.stale and anchor.model_id == model
            and 0 <= anchor.message_count <= n_messages and anchor.prompt_tokens >= 0)


def estimate_prompt(context: Any, fixed: FixedCount | int,
                    anchor: ProviderAnchor | None) -> PromptEstimate:
    cfg = context.model_config
    model = cfg.model_id
    provider = _provider_value(cfg.provider)
    fixed_total = fixed.total if isinstance(fixed, FixedCount) else int(fixed)
    messages = list(context.messages)
    own = fixed_total + count_history(messages, model, provider)
    if not _anchor_usable(anchor, model, len(messages)):
        return PromptEstimate(tokens=own, source="own", own_tokens=own)
    appended = count_history(messages[anchor.message_count:], model, provider)
    padded = -(-appended * _PAD_NUM // _PAD_DEN)
    fixed_delta = 0 if anchor.fixed_tokens is None else fixed_total - anchor.fixed_tokens
    anchored = max(0, anchor.prompt_tokens + fixed_delta + padded)
    disagreement = abs(own - anchored) / anchored if anchored else None
    note = None
    if disagreement is not None and disagreement > DISAGREEMENT_NOTE_RATIO:
        note = (f"Token counts disagree: this app counts {own:,}, the provider's "
                f"figure gives {anchored:,} ({disagreement:.0%} apart). The "
                f"provider's figure is used.")
        _log.info("compaction budget: counts disagree for %s: own=%d anchored=%d (%.1f%%)",
                  model, own, anchored, disagreement * 100)
    return PromptEstimate(tokens=anchored, source="provider", own_tokens=own,
                          anchored_tokens=anchored, disagreement=disagreement, note=note)


# ---------------------------------------------------------------------------
# C8 -- what a change rewrites in the cache (the one vendor table)
# ---------------------------------------------------------------------------
# https://platform.claude.com/docs/en/build-with-claude/prompt-caching:
# the cache hierarchy is tools -> system -> messages; a change at one level
# invalidates it and every level after it; tool_choice, images, thinking
# parameters and effort invalidate the message blocks.

CACHE_LEVELS = ("tools", "system", "messages")


@dataclass(frozen=True)
class CacheKeyInputs:
    tools: str
    system: str
    tool_choice: str
    has_images: bool
    thinking: str
    effort: str


def _digest(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _has_images(messages: Iterable[Mapping[str, Any]]) -> bool:
    for m in messages:
        content = m.get("content")
        if not isinstance(content, list):
            continue
        for p in content:
            if not isinstance(p, Mapping):
                continue
            if p.get("type") in ("image", "image_url"):
                return True
            inner = p.get("content")
            if p.get("type") == "tool_result" and isinstance(inner, list) and any(
                    isinstance(q, Mapping) and q.get("type") in ("image", "image_url") for q in inner):
                return True
    return False


def cache_key_inputs(context: Any, tool_choice: Any = None) -> CacheKeyInputs:
    spec = context.thinking_spec
    return CacheKeyInputs(
        tools=_digest([canonical_tool_text(t) for t in context.enabled_tools]),
        system=_digest(list(context.system_blocks)),
        tool_choice=_digest(tool_choice),
        has_images=_has_images(context.messages),
        thinking=_digest([getattr(spec.mode, "value", spec.mode), spec.budget_tokens]),
        effort=_digest(getattr(context.effort_level, "value", context.effort_level)),
    )


def cache_invalidation(before: CacheKeyInputs, after: CacheKeyInputs) -> tuple[str, ...]:
    if before.tools != after.tools:
        return CACHE_LEVELS
    if before.system != after.system:
        return CACHE_LEVELS[1:]
    if (before.tool_choice, before.has_images, before.thinking, before.effort) != \
            (after.tool_choice, after.has_images, after.thinking, after.effort):
        return CACHE_LEVELS[2:]
    return ()


@dataclass(frozen=True)
class CacheNotice:
    text: str | None
    fingerprint: str | None


_LEVEL_WORDS = {"tools": "the tool list", "system": "the system prompt", "messages": "the conversation"}


def cache_change_notice(before: CacheKeyInputs, after: CacheKeyInputs,
                        last_noticed: str | None, *, caches: bool = True) -> CacheNotice:
    """One notice per distinct change; the caller keeps ``fingerprint`` (the
    per-chat state does) and passes it back as ``last_noticed``."""
    levels = cache_invalidation(before, after)
    if not levels or not caches:
        return CacheNotice(None, last_noticed)
    fp = _digest([before.__dict__, after.__dict__])
    if fp == last_noticed:
        return CacheNotice(None, last_noticed)
    text = (f"This change rewrites the provider's cache from {_LEVEL_WORDS[levels[0]]} "
            f"onward, so the next request cannot reuse the cached copy of that part.")
    return CacheNotice(text, fp)
