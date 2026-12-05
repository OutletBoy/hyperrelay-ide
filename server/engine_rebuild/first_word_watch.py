"""first_word_watch.py -- a reply that has not started yet is shown as waiting,
and Stop ends the wait at once (slowwait).

Plan: docs/PLANS/ide-chat-experience/2026-10-29-slowwait-a-slow-start-is-shown-and-stop-works.md
Guide: docs/Master-Project-Guide/rebuild/backend/providers/api-client.md

Why: a provider can hold a request for minutes before its model says anything
(measured 2026-10-28 on gemini-3.8-flash), and the send awaited it with no time
limit. The page showed a blank bubble, and because the pump reads the Stop flag
only between events (``stop_broker``), a send that yields nothing never heard
Stop.

Where: ``watch`` wraps each attempt inside ``api_client._retry_on_transient``,
the one place every provider's send passes through -- a single key, every
same-key retry and every key of a pool (``key_pool_stream`` runs the same
retry per key) -- so each attempt gets a fresh watch. Never a per-provider
timer.

What, while the attempt has yielded nothing:
* it hears the turn's Stop at once (``turn_cancel``; a send outside a
  registered turn reads the Stop flag every ``WAIT_TICK_S``); stopped: the provider call is
  closed (cancelling the SDK request) and one ``ProviderWaiting`` is yielded so
  the pump, which only checks between events, hears the Stop and ends the
  reply as any Stop does (interrupted, no error, the key pool untouched). A
  consumer that pulls again gets a clean end;
* after ``NOTICE_AFTER_S`` it yields ``ProviderWaiting`` each tick (the page
  shows the newest; a page opened mid-wait draws the next one);
* past ``FIRST_WORD_CEILING_S`` the attempt ends with one non-retriable
  ``TurnError(code="provider_no_start")``. A slow start inside the ceiling is
  never cut: a big reasoning model can be silent for minutes on purpose. The
  error is raised outside the key pool's classifier, so a pool never rotates
  on it and no key is marked (the hold is the model's, every key meets it).

Usage is not a start (fix round 1): a bridge can report token usage before the
model writes anything (the Anthropic bridge sends it at ``message_start``), so
``USAGE_EVENTS`` never end the watch. They are held and sent on, in order, just
before the first other event, or when the attempt ends (its end, a Stop, the
ceiling, an error) -- never lost, never dropped. The first event of any other
kind ends the watch for the attempt; every event after it passes untouched. Elapsed time is a monotonic clock, so a clock set back
never shows a negative or shrinking wait.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, AsyncGenerator, Callable

from server.engine_rebuild import stop_broker, turn_cancel
from server.engine_rebuild.provider_names import PROVIDER_NAMES
from server.engine_rebuild.stream_events import (
    CacheTokensUsed,
    InputTokensUsed,
    OutputTokensUsed,
    ProviderWaiting,
    StreamEvent,
    TurnError,
)

_log = logging.getLogger(__name__)

WAIT_TICK_S: float = 2.0
NOTICE_AFTER_S: float = 10.0
FIRST_WORD_CEILING_S: float = 600.0

#: The clock elapsed time is measured with (monotonic: immune to clock changes).
_clock: Callable[[], float] = time.monotonic

UNKNOWN_LABEL = "the model"
#: Token accounting: reported, not written by the model, so never a start.
#: Test-pinned to every ``*TokensUsed`` event in ``stream_events``.
USAGE_EVENTS: tuple[type, ...] = (InputTokensUsed, OutputTokensUsed, CacheTokensUsed)
_END = object()


def provider_label(context: Any) -> str:
    """The plain provider name for *context* ("Google"), or "the model" when
    the provider is missing or unknown."""
    try:
        provider = context.model_config.provider
    except AttributeError:
        return UNKNOWN_LABEL
    value = getattr(provider, "value", provider)
    if not isinstance(value, str) or value == "unknown":
        return UNKNOWN_LABEL
    return PROVIDER_NAMES.get(value, UNKNOWN_LABEL)


def _sentence_start(label: str) -> str:
    """The label as the first word of a sentence: only an article is capitalised
    ("the model" -> "The model"; "xAI" stays "xAI")."""
    for article in ("the ", "an ", "a "):
        if label.startswith(article):
            return article.capitalize() + label[len(article):]
    return label


def waiting(label: str, waited_s: float) -> ProviderWaiting:
    """The notice for *label* after *waited_s* seconds. The message carries no
    count, so a screen reader is not told a new number every tick."""
    message = "%s has not started answering yet. Stop ends the wait." % _sentence_start(label)
    return ProviderWaiting(provider_label=label, waited_s=round(max(0.0, waited_s), 1),
                           message=message)


def no_start_error(label: str, ceiling_s: float | None = None) -> TurnError:
    """The ceiling's error: one clear line, never retried, never a key's fault."""
    ceiling_s = FIRST_WORD_CEILING_S if ceiling_s is None else ceiling_s
    minutes = int(round(ceiling_s / 60.0))
    span = "%d minute%s" % (minutes, "" if minutes == 1 else "s") if minutes else (
        "%d seconds" % max(1, int(round(ceiling_s))))
    return TurnError(
        code="provider_no_start",
        message=("%s did not start answering in %s. Try again, or pick a faster model."
                 % (_sentence_start(label), span)),
        retriable=False,
    )


async def _close(pending: "asyncio.Future | None", gen: Any) -> None:
    """Cancel the pending first pull and close the provider generator."""
    if pending is not None and not pending.done():
        pending.cancel()
        await asyncio.wait({pending})
    if pending is not None and pending.done() and not pending.cancelled():
        pending.exception()          # retrieved: never logged as "never retrieved"
    try:
        await gen.aclose()
    except Exception:  # noqa: BLE001 -- a bridge's own close must not mask the Stop
        _log.debug("first_word_watch: provider close failed", exc_info=True)


async def watch(
    fn: Callable[..., AsyncGenerator[StreamEvent, None]],
    context: Any,
    *,
    tick: float | None = None,
    notice_after: float | None = None,
    ceiling: float | None = None,
    clock: Callable[[], float] | None = None,
) -> AsyncGenerator[StreamEvent, None]:
    """``fn(context)``, watched until its first event (module docstring)."""
    tick = WAIT_TICK_S if tick is None else tick
    notice_after = NOTICE_AFTER_S if notice_after is None else notice_after
    ceiling = FIRST_WORD_CEILING_S if ceiling is None else ceiling
    clock = clock or _clock
    session = getattr(context, "session_id", "") or ""
    gen = fn(context)

    async def _first() -> Any:
        try:
            return await gen.__anext__()
        except StopAsyncIteration:
            return _END

    pending: asyncio.Future | None = None
    held: list = []                              # usage before the first word
    stop = turn_cancel.stop_waiter(session)      # stopall-a: Stop wakes the wait at once
    try:
        start = clock()
        waited = 0.0
        label = ""
        pending = asyncio.ensure_future(_first())
        while True:
            done, _ = await asyncio.wait({pending} if stop is None else {pending, stop},
                                         timeout=tick, return_when=asyncio.FIRST_COMPLETED)
            if pending in done:
                try:
                    first, pending = pending.result(), None
                except Exception:                # a provider's own error, after its usage
                    pending = None
                    for event in held:
                        yield event
                    raise
                if not isinstance(first, USAGE_EVENTS):
                    break
                # Usage only arrives at a stream's start and end, never as a
                # stream of its own, so the next pull is watched as before.
                held.append(first)
                pending = asyncio.ensure_future(_first())
                continue
            label = label or provider_label(context)
            if session and ((stop is not None and stop.done()) or stop_broker.is_stopped(session)):
                await _close(pending, gen)
                for event in held:
                    yield event
                yield waiting(label, waited)   # wakes the pump; it ends the reply
                return
            waited = max(waited, clock() - start)
            if waited >= ceiling:
                await _close(pending, gen)
                for event in held:
                    yield event
                raise no_start_error(label, ceiling)
            if waited >= notice_after:
                yield waiting(label, waited)
        for event in held:
            yield event
        if first is _END:
            return
        yield first
        async for event in gen:
            yield event
    finally:
        if stop is not None and not stop.done():
            stop.cancel()
        await _close(pending, gen)


__all__ = ["FIRST_WORD_CEILING_S", "NOTICE_AFTER_S", "USAGE_EVENTS", "WAIT_TICK_S",
           "no_start_error", "provider_label", "waiting", "watch"]
