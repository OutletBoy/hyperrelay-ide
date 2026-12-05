"""
Rebuild Engine -- the chat's true size (chatsize-c C1)
======================================================
One READING per provider call: the size of the prompt that call sent, the
model's window, and the time it was read. It is never a sum: a chat of three
tool rounds reads the third call's prompt, not the three added up.

Plan: docs/PLANS/loop-mods/2026-11-20-chatsize-the-seat-sees-its-true-size-and-steers-its-refresh-point.md
("Revision 2026-11-21 03:10", C1-C3). Guide:
docs/Master-Project-Guide/rebuild/backend/streaming/context-stats.md ("The chat's true size").

Read from the usage the bridges ALREADY emit -- ``InputTokensUsed`` (the
provider's prompt figure) and ``CacheTokensUsed`` (its cache receipt) -- and
nothing else; no bridge is taught anything here.

THE ONE ASYMMETRY (cache_usage_mapping.py's module note, restated where it
could be got wrong): Anthropic's ``input_tokens`` is only the part after the
last cache breakpoint, so its whole prompt is input + cache read + cache
write. Every other provider's prompt figure ALREADY counts its cached part,
so adding the cache there would count it twice. A provider this module has
never heard of reads its own prompt figure: the safe side never adds twice.

The window comes from the resolved capability profile (CLAUDE.md sec-4.6:
never a list of model names). A window the profile only knows from its floor,
or one that is not a positive whole number, reads as "window not known" and
the floor stands in, so nothing ever divides by zero.
"""
from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass
from typing import Any

from server.engine_rebuild.context_fill_event import ContextFill
from server.engine_rebuild.stream_events import CacheTokensUsed

_log = logging.getLogger(__name__)

#: A reading older than this is shown as its age, never as the current size
#: (the loop's own freshness, tools/cc-relay/lib/compact_gate.py FRESH_SEC).
FRESH_SEC: int = 15 * 60

#: The window that stands in when the model's own is not known
#: (capabilities/floor.py, the floor layer's ``context_window``).
FLOOR_WINDOW: int = 128_000

#: The size is the provider's own prompt figure (it counts its cached part).
BASIS_PROMPT = "prompt_figure"
#: The size is input + cache read + cache write (the figure leaves the cache out).
BASIS_INPUT_PLUS_CACHE = "input_plus_cache"

#: The providers whose prompt figure LEAVES OUT the cached part. Closed set:
#: tests/test_context_fill.py pins it to the providers the cache-telemetry
#: registry reads through the Anthropic reader (ADR-072 parity), and a
#: provider outside it is read on its prompt figure alone.
CACHE_OUTSIDE_PROMPT: frozenset[str] = frozenset({"anthropic"})


def _now() -> float:
    """The reading's clock (a seam the tests move by hand)."""
    return time.time()


def _whole(value: Any) -> int | None:
    """A non-negative whole number, or None for anything torn (a bool, a
    string, a float, a negative)."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


@dataclass(frozen=True)
class FillReading:
    """One reading of the chat's size, as the engine recorded it."""
    tokens: int
    window: int
    window_known: bool
    basis: str
    at: float

    @property
    def percent(self) -> float:
        """Percent of the window, over 100 when the prompt is past it."""
        return self.tokens * 100.0 / self.window

    def age_sec(self, now: float | None = None) -> int:
        """Whole seconds since the reading (0 for a reading dated ahead)."""
        now = _now() if now is None else now
        return max(0, int(now - self.at))


def _provider_key(provider: Any) -> str:
    return str(getattr(provider, "value", provider) or "").lower()


def window_for(model: str) -> tuple[int, bool]:
    """``(window, known)`` for *model* from its resolved capability profile.
    Unknown (floor-only), torn, zero or a failing resolver: the floor, False."""
    try:
        from server.engine_rebuild import capabilities
        from server.engine_rebuild.capabilities.profile import Layer
        profile = capabilities.resolve(model, {"model": model})
        window = _whole(profile.context_window)
        if not window or profile.provenance.get("context_window") == Layer.FLOOR:
            return FLOOR_WINDOW, False
        return window, True
    except Exception as exc:            # noqa: BLE001 - not known, never a crash
        _log.debug("context_fill: window for %r not resolved (%s)", model, exc)
        return FLOOR_WINDOW, False


def read_fill(provider: Any, model: str, input_tokens: Any,
              cache: CacheTokensUsed | None, now: float | None = None) -> FillReading | None:
    """The reading for ONE provider call, or None when its usage gives no size.

    *input_tokens* is the call's ``InputTokensUsed.tokens`` (None when the call
    sent none); *cache* its ``CacheTokensUsed`` (None when it sent none).
    """
    prompt = _whole(input_tokens)
    if _provider_key(provider) in CACHE_OUTSIDE_PROMPT and cache is not None:
        parts = (cache.cache_read_tokens, cache.cache_written_tokens,
                 cache.uncached_input_tokens if prompt is None else prompt)
        parts = tuple(_whole(p) for p in parts)
        if None in parts:
            return None
        tokens, basis = sum(parts), BASIS_INPUT_PLUS_CACHE
    elif prompt is not None:
        tokens, basis = prompt, BASIS_PROMPT
    else:
        return None
    window, known = window_for(model)
    return FillReading(tokens=tokens, window=window, window_known=known,
                       basis=basis, at=_now() if now is None else now)


def _tokens(n: int) -> str:
    """166700 -> "166.7K", 1000000 -> "1M" (integer rounding: the loop's
    own_tools._tokens and the page's tokensWords say the same)."""
    tenths, unit = (n + 50) // 100, "K"
    if tenths >= 10000:
        tenths, unit = (n + 50000) // 100000, "M"
    whole, part = divmod(tenths, 10)
    return "%d%s%s" % (whole, ".%d" % part if part else "", unit)


def _percent_words(reading: FillReading) -> int:
    """The percent the person reads: rounded half up, over 100 as read."""
    return int(math.floor(reading.percent + 0.5))


def fill_words(reading: FillReading | None, now: float | None = None) -> str:
    """The size as the person reads it: "166.7K of 1M, 17%" while fresh;
    "size not read for N min" when older than FRESH_SEC; "size not read yet"
    when there is no reading. Never 0 for a size nobody read."""
    if reading is None:
        return "size not read yet"
    age = reading.age_sec(now)
    if age > FRESH_SEC:
        mins = age // 60
        return "size not read for %s" % ("%d min" % mins if mins < 120 else "%d h" % (mins // 60))
    of = _tokens(reading.window) + ("" if reading.window_known else " (window not known)")
    return "%s of %s, %d%%" % (_tokens(reading.tokens), of, _percent_words(reading))


def wire_fill(reading: FillReading | None, now: float | None = None) -> ContextFill | None:
    """The reading as the context_stats frame carries it (its age at build)."""
    if reading is None:
        return None
    return ContextFill(tokens=reading.tokens, window=reading.window,
                       window_known=reading.window_known, basis=reading.basis,
                       age_sec=reading.age_sec(now))


def fill_report(reading: FillReading | None, now: float | None = None) -> dict[str, Any]:
    """What ``context_inspect`` hands the model: the same words as the meter
    and the numbers behind them (C3)."""
    if reading is None:
        return {"kind": "no_reading_yet", "words": fill_words(None),
                "note": "No call of this chat has reported its size yet."}
    age = reading.age_sec(now)
    return {
        "kind": "context_fill",
        "words": fill_words(reading, now),
        "tokens": reading.tokens,
        "window": reading.window,
        "window_known": reading.window_known,
        "percent": round(reading.percent, 1),
        "tokens_left_in_window": reading.window - reading.tokens,
        "age_sec": age,
        "fresh": age <= FRESH_SEC,
        "basis": reading.basis,
        "note": ("tokens is the size of the whole prompt the last call sent "
                 "(this chat's fill), read from the provider's own usage report; "
                 "it is a reading, not a sum. The IDE does not refresh a chat "
                 "by itself yet."),
    }


def read_call_fill(context: Any, usage: Any) -> FillReading | None:
    """chatsize-c C1: one model call's prompt figure and cache receipt (a
    ``turn_handler._CallUsage``), read into the chat's true size; None when
    the call gave no usable size. Fails open: a reading that raises is no
    reading, never a crash. Moved here from turn_handler (aimakeup-d, sec-9)."""
    if usage is None:
        return None
    try:
        return read_fill(context.model_config.provider, context.model_config.model_id,
                         usage.prompt, usage.cache)
    except Exception as exc:            # noqa: BLE001 - no reading, never a crash
        _log.debug("context_fill: no reading for this call (%s)", exc)
        return None


def keep_fill(store: Any, reading: FillReading | None) -> ContextFill | None:
    """Keep *reading* as the store's ``last_fill`` -- REPLACING the last one,
    never added -- and return the wire form of what the store now holds. No
    reading leaves the last one in place, with its age. A store that cannot
    keep it is logged and the turn goes on."""
    try:
        if reading is not None:
            store.record_fill(reading)
    except Exception as exc:            # noqa: BLE001 - the turn goes on
        _log.warning("context_fill: the reading was not kept (%s)", exc)
    return wire_fill(getattr(store, "last_fill", None))
