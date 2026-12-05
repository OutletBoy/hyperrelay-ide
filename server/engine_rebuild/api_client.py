"""
Rebuild Engine -- Provider Dispatch & Retry
============================================
Entry point for all LLM streaming calls.  Routes requests to the
appropriate provider normalizer, wrapping each call in retry logic
with exponential backoff for transient failures.

The ``stream_api_call`` function implements the ``StreamFn`` protocol
consumed by ``turn_handler.stream_turn()``.

Non-streaming helpers
---------------------
``request_token_count`` -- asynchronous, non-streaming wrapper around the
Anthropic ``POST /v1/messages/count_tokens`` endpoint.  Raises
``TokenCountUnavailable`` on any failure so the caller (``token_counter.py``)
can fall through to its offline Tier-2 path without propagating the error.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
import math
import random
from collections.abc import AsyncGenerator
from typing import Any, Callable

import anthropic

from server.engine_rebuild import first_word_watch, quota_pace, turn_cancel
from server.engine_rebuild.model_router import Provider
from server.engine_rebuild.stream_events import ModelNotice, ModelRefusal, StreamEvent, TurnError
from server.engine_rebuild.turn_handler import StreamRestarted, TurnContext

_log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Typed exception for the token-count API path
# ---------------------------------------------------------------------------

class TokenCountUnavailable(Exception):
    """Raised when the Anthropic token-count API call cannot be completed.

    Callers that catch this exception should treat the API-based count as
    unavailable and proceed with an offline fallback.  The exception carries
    a plain diagnostic message but does not expose SDK internals -- the
    upstream SDK exception is stored as ``__cause__`` via ``raise ... from``.
    """


# ---------------------------------------------------------------------------
# Non-streaming: Anthropic token-count endpoint wrapper
# ---------------------------------------------------------------------------

async def request_token_count(
    *,
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    system_text: str = "",
    tools: list[dict[str, Any]] | None = None,
) -> int:
    """Query the Anthropic token-count endpoint and return the input token total.

    This is a non-streaming, single-request async call.  The function constructs
    a minimal ``AsyncAnthropic`` client from the supplied key and calls
    ``client.messages.count_tokens``.  The only field extracted from the response
    is ``input_tokens`` -- the total token count across messages, system, and
    tools as reported by Anthropic's server-side tokenizer.

    Parameters
    ----------
    api_key:
        Anthropic API key.  Must be non-empty; the caller is responsible for
        checking before dispatching.
    model:
        Anthropic model identifier (e.g. ``"claude-sonnet-4-6"``).  Passed
        directly to the count_tokens request body.
    messages:
        List of message dicts in Anthropic ``MessageParam`` shape
        (each carries ``role`` and ``content``).
    system_text:
        Optional system prompt text.  Passed as the ``system`` field so the
        returned count reflects the full context the model would see.
    tools:
        Optional list of tool definition dicts.  Included so the count covers
        the token overhead of any active tool schemas.

    Returns
    -------
    int
        The ``input_tokens`` value from the API response -- the authoritative
        server-side token count for the provided context.

    Raises
    ------
    TokenCountUnavailable
        On any SDK exception (auth errors, rate limits, network failures,
        malformed responses, etc.).  The original exception is chained as
        ``__cause__`` for diagnostic logging.
    """
    client = anthropic.AsyncAnthropic(api_key=api_key)

    # Build keyword arguments; system and tools are omitted when absent to
    # avoid passing empty-string or empty-list values that the API would still
    # tokenize as overhead.
    call_kwargs: dict[str, Any] = {
        "model": model,
        "messages": messages,
    }
    if system_text:
        call_kwargs["system"] = system_text
    if tools:
        call_kwargs["tools"] = tools

    try:
        response = await client.messages.count_tokens(**call_kwargs)
        return int(response.input_tokens)
    except Exception as exc:
        raise TokenCountUnavailable(
            f"Anthropic count_tokens call failed for model '{model}': {exc}"
        ) from exc


# ---------------------------------------------------------------------------
# Provider routing
# ---------------------------------------------------------------------------

_DEFERRED_PROVIDERS: frozenset[Provider] = frozenset({
    Provider.BEDROCK,
})


# Local (keyless) provider classes. All three stream on the OpenAI-compatible
# wire (openai_stream) with the agent's base_url -- one compat path serves the
# lot. Their dispatch arm sits ABOVE the Provider.OPENAI fork so a local record
# NEVER enters the Responses-API branch (locals are native_search=False, spec
# Sec 7) and model_web_search_capable is never consulted for them. B6-a1.
_LOCAL_COMPAT_PROVIDERS: frozenset[Provider] = frozenset({
    Provider.OLLAMA,
    Provider.LMSTUDIO,
    Provider.OPENAI_COMPAT,
})


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

async def stream_api_call(
    context: TurnContext,
) -> AsyncGenerator[StreamEvent, None]:
    """Dispatch to the correct provider normalizer and stream events.

    Implements the ``StreamFn`` protocol.  Provider selection is driven by
    ``context.model_config.provider``.  The Anthropic path is wrapped in
    automatic retry; all other providers yield an appropriate error event
    until their normalizers are implemented.

    modelsense-floor (addenda 2 item 4, 3): a reasoning level the person chose
    that the request does not carry (or carries as another level) is SHOWN,
    once per chat, before the bridge's first event. The bridge reports the
    request it really built through ``context.wire_tap``; nothing is built
    twice and no bridge state is touched (reasoning_notice).
    """
    from server.engine_rebuild import reasoning_notice as notice  # local: cycle
    from server.engine_rebuild.sampling import send_with_sampling  # local: cycle

    try:
        tap = notice.arm_reasoning_notice(context)
        if tap is not None:
            context = dataclasses.replace(context, wire_tap=tap)
    except Exception:  # a notice must never break the send
        _log.debug("reasoning notice: not armed", exc_info=True)
        tap = None
    # aimakeup-d: a temperature or top-p the provider refuses is sent again without it
    async with contextlib.aclosing(send_with_sampling(context, _stream_provider)) as events:
        async for event in events:
            text = notice.take_reasoning_notice(tap)
            if text:
                yield ModelNotice(text=text)
            yield event


async def _stream_provider(
    context: TurnContext,
) -> AsyncGenerator[StreamEvent, None]:
    """The provider fork behind ``stream_api_call``: one send, always closed
    with the turn (slowwait fix round 1: a page that goes away mid-wait closes
    the watch, its pending pull and the provider request at once)."""
    # Off the turn's loop (stopall-a-fix2): a bridge's first import loads its
    # SDK -- over a second for Google on a cold server -- and on the loop it
    # would keep a Stop from being heard until it ended.
    picked = await asyncio.to_thread(_pick_bridge, context)
    if isinstance(picked, TurnError):
        yield picked
        return
    async with contextlib.aclosing(_send(picked, context)) as events:
        async for event in events:
            yield event


def _pick_bridge(context: TurnContext) -> Any:
    """The provider bridge for *context*, or the ``TurnError`` that ends it."""
    provider = context.model_config.provider

    if provider in _LOCAL_COMPAT_PROVIDERS:
        # Local (keyless) classes -> the OpenAI-compat wire DIRECTLY, above the
        # Provider.OPENAI fork (never the Responses API; spec Sec 7). Same retry
        # wrap as every other arm.
        from server.engine_rebuild.openai_stream import stream_openai

        return stream_openai

    if provider == Provider.ANTHROPIC:
        from server.engine_rebuild.anthropic_stream import stream_anthropic

        return stream_anthropic

    if provider == Provider.GOOGLE:
        from server.engine_rebuild.google_stream import stream_google

        return stream_google

    if provider == Provider.XAI:
        # Web-search-capable xAI (grok-4 / grok-code) runs its ENTIRE turn on
        # the Responses API (single-source gate, ADR-026); non-capable models
        # stay on the untouched Chat-Completions path. Both wrapped for retry
        # parity (spec Sec 3.1). NO native search is offered in Slice 1a.
        from server.engine_rebuild.model_router import model_web_search_capable

        if model_web_search_capable(context.model_config.model_id, provider):
            from server.engine_rebuild.responses_stream import stream_responses

            return stream_responses
        else:
            from server.engine_rebuild.xai_stream import stream_xai

            return stream_xai

    if provider == Provider.OPENAI:
        # Every OpenAI model runs its ENTIRE turn on the Responses API.
        # model_web_search_capable still decides whether native web search is
        # OFFERED (request shaping in the Responses payload), not which
        # endpoint the turn uses. openai_compat stays on chat completions via
        # _LOCAL_COMPAT_PROVIDERS above. No named gpt-5-search-api routing
        # exception exists in this branch -- that id is False on the offering
        # gate and otherwise follows this same Responses route.
        from server.engine_rebuild.responses_stream import stream_responses

        return stream_responses

    if provider == Provider.DEEPSEEK:
        from server.engine_rebuild.deepseek_stream import stream_deepseek

        return stream_deepseek

    if provider == Provider.VERTEX:
        from server.engine_rebuild.vertex_stream import stream_vertex

        return stream_vertex

    if provider in _DEFERRED_PROVIDERS:
        return TurnError(
            code="provider_not_implemented",
            message=(
                f"Provider '{provider.value}' streaming is not yet "
                f"wired in the rebuild engine"
            ),
            retriable=False,
        )

    return TurnError(
        code="unknown_provider",
        message=(
            f"Unrecognized provider '{provider.value}' for model "
            f"'{context.model_config.model_id}'"
        ),
        retriable=False,
    )


# ---------------------------------------------------------------------------
# Retry wrapper with exponential backoff + jitter
# ---------------------------------------------------------------------------

_BACKOFF_BASE: float = 0.5
_DEFAULT_MAX_ATTEMPTS: int = 3
_QUOTA_MAX_WAIT_S: float = 60.0
# keyrot-a: False ends a send on a 429 instead of re-sending it to the same
# key. Only the loop's headless seat turns it off, for the length of one
# free-tier run (tools/cc-relay/lib/api_run_guard.installed): Google counts a
# refused request against the key's per-minute and per-day limits, so a blind
# re-send inside the same minute only spends them. Every other caller keeps
# the default; any other transient error (a 5xx, a drop) is retried as ever.
RESEND_RATE_LIMIT_ON_SAME_KEY: bool = True


def _rate_limit_not_resent(err: TurnError) -> bool:
    """True for a 429 while ``RESEND_RATE_LIMIT_ON_SAME_KEY`` is off. The
    status is the error's own or the SDK error's under it (a bridge may
    raise from one, as the Anthropic and Gemini SDK bridges do)."""
    if RESEND_RATE_LIMIT_ON_SAME_KEY:
        return False
    from server.engine_rebuild.key_pool_errors import status_of  # local: cycle

    return status_of(err) == 429


def _is_google_context(context: Any) -> bool:
    """Allow-list: True only for Google AI Studio or Vertex sends."""
    mc = getattr(context, "model_config", None)
    return getattr(mc, "provider", None) in (Provider.GOOGLE, Provider.VERTEX)


def _valid_wait_seconds(err: TurnError, body: Any) -> float | None:
    """Validated named wait in seconds, else ``None``.

    An explicit non-number, bool, negative or non-finite ``retry_after_s`` on
    ``err`` is rejected as ``None`` rather than guessed around; when absent,
    falls back to ``retry_after_seconds`` over ``body``.
    """
    raw = getattr(err, "retry_after_s", None)
    if raw is not None:
        if (isinstance(raw, (int, float)) and not isinstance(raw, bool)
                and math.isfinite(raw) and raw >= 0.0):
            return float(raw)
        return None
    from server.engine_rebuild.key_pool_errors import retry_after_seconds  # local: cycle

    return retry_after_seconds(None, body)


def _google_surface(context: Any) -> str:
    mc = getattr(context, "model_config", None)
    provider = getattr(mc, "provider", None)
    if provider == Provider.VERTEX:
        return "vertex"
    if provider == Provider.GOOGLE:
        return "google"
    return ""


def _learn_zero_plan_fact(err: TurnError, context: Any, *, reason: str = "") -> None:
    """Record a Google ``limit: 0`` plan fact for ``context``'s bound key. Never raises."""
    surface = _google_surface(context)
    if not surface:
        return
    from server.engine_rebuild.key_pool_errors import status_of  # local: cycle
    if status_of(err) != 429:
        return
    from server.engine_rebuild import gemini_client_errors as gce, key_plan_facts  # local: cycle
    body = gce.extract_error_body(err)
    low = str(body or "").lower()
    if "prepay" in low or "credits depleted" in low:
        return
    if gce.classify_429_body(body).kind != "zero":
        return
    api_key = getattr(context, "api_key", "") or ""
    model_id = getattr(getattr(context, "model_config", None), "model_id", "") or ""
    project = getattr(context, "vertex_project", "") or ""
    if not api_key or not model_id:
        return
    try:
        key_plan_facts.learn(
            surface, api_key, model_id, vertex_project=project, reason=reason,
        )
    except Exception as exc:  # noqa: BLE001 -- learning must never alter refusal
        _log.warning("key_plan_facts learn skipped (%s)", type(exc).__name__)


def _clear_plan_fact_on_success(context: Any) -> None:
    """Clear any learned ``limit: 0`` fact after a real Google answer. Never raises."""
    surface = _google_surface(context)
    if not surface:
        return
    api_key = getattr(context, "api_key", "") or ""
    model_id = getattr(getattr(context, "model_config", None), "model_id", "") or ""
    project = getattr(context, "vertex_project", "") or ""
    if not api_key or not model_id:
        return
    try:
        from server.engine_rebuild import key_plan_facts  # local: cycle
        key_plan_facts.clear(surface, api_key, model_id, vertex_project=project)
    except Exception as exc:  # noqa: BLE001
        _log.warning("key_plan_facts clear skipped (%s)", type(exc).__name__)


def _google_quota_action(
    err: TurnError,
    context: Any,
    quota_retried: bool,
    pacer: quota_pace.QuotaPacer,
) -> tuple[str, float, str]:
    """Decide Q2/Q3/R2 handling for a Google 429.

    Returns ``("default", 0.0, "")`` for every non-Google send, every non-429,
    prepay-wallet 429s, and ``busy`` 429s. For ``zero`` (``limit: 0``) learns
    the plan fact and returns ``("zero_final", 0.0, words)``; for ``quota``
    returns ``("retry", wait_s, words)`` or ``("final", 0.0, words)``.
    """
    if not _is_google_context(context):
        return ("default", 0.0, "")
    from server.engine_rebuild.key_pool_errors import status_of  # local: cycle
    if status_of(err) != 429:
        return ("default", 0.0, "")

    from server.engine_rebuild import gemini_client_errors as gce, key_plan_facts, vertex_url  # local: cycle
    body = gce.extract_error_body(err)
    low = str(body or "").lower()
    if "prepay" in low or "credits depleted" in low:
        return ("default", 0.0, "")
    rl = gce.classify_429_body(body)
    model_id = getattr(getattr(context, "model_config", None), "model_id", "") or ""
    display = vertex_url.model_display(model_id)
    api_key = getattr(context, "api_key", "") or ""
    single_key = getattr(context, "key_pool", None) is None
    now = pacer.wall_now()

    if rl.kind == "zero":
        if rl.free_tier:
            zero_msg = (
                err.message
                if gce.FREE_TIER_PHRASE in (err.message or "")
                else gce.google_429_words(body, model=model_id, retrying=False, now=now)
            )
        else:
            zero_msg = key_plan_facts.zero_limit_words(model_id)
        if api_key and model_id:
            try:
                key_plan_facts.learn(
                    _google_surface(context), api_key, model_id,
                    vertex_project=getattr(context, "vertex_project", "") or "",
                    reason=zero_msg,
                )
            except Exception as exc:  # noqa: BLE001 -- refusal stands on write error
                _log.warning("key_plan_facts learn failed (%s)", type(exc).__name__)
        return ("zero_final", 0.0, zero_msg)

    if rl.kind != "quota":
        return ("default", 0.0, "")

    wait_s = _valid_wait_seconds(err, body)

    if rl.window == "day":
        day_msg = gce.google_429_words(body, model=model_id, retrying=False, now=now)
        if api_key and single_key:
            pacer.learn_day_exhausted(
                api_key, model_id, gce.next_pacific_midnight(now), day_msg,
            )
        return ("final", 0.0, day_msg)

    if api_key and single_key and rl.limit is not None and rl.limit > 0 and rl.window == "minute":
        pacer.learn_minute_cap(api_key, model_id, rl.limit, model_display=display)

    if (err.retriable and not _rate_limit_not_resent(err) and not quota_retried
            and wait_s is not None and 0.0 <= wait_s <= _QUOTA_MAX_WAIT_S):
        wait_msg = gce.google_429_words(
            body, model=model_id, retry_after_s=wait_s, retrying=True, now=now,
        )
        return ("retry", wait_s, wait_msg)

    final_msg = gce.google_429_words(
        body, model=model_id, retry_after_s=wait_s, retrying=False, now=now,
    )
    return ("final", 0.0, final_msg)


def _send(
    fn: Callable[..., AsyncGenerator[StreamEvent, None]],
    context: TurnContext,
) -> AsyncGenerator[StreamEvent, None]:
    """Every provider arm's send. A single-key send is today's
    ``_retry_on_transient``, exactly (plan decision 2). A send through a key
    pool moves to the pool's next key on a key's own limit instead of
    re-sending to the same key; a provider's passing trouble (5xx, a dropped
    connection) still takes today's same-key retry (keypool-a2)."""
    pool = getattr(context, "key_pool", None)
    if pool is None:
        return _retry_on_transient(fn, context)
    from server.engine_rebuild import key_pool_stream  # local: cycle

    if not isinstance(pool, key_pool_stream.KeyPoolHandle):
        return _retry_on_transient(fn, context)
    return key_pool_stream.stream_pooled(fn, context, pool, retry=_retry_on_transient)


async def _retry_on_transient(
    fn: Callable[..., AsyncGenerator[StreamEvent, None]],
    context: TurnContext,
    max_attempts: int = _DEFAULT_MAX_ATTEMPTS,
) -> AsyncGenerator[StreamEvent, None]:
    """Execute *fn* with automatic retry on transient failures.

    Retry policy:
        - Up to *max_attempts* total invocations.
        - Exponential backoff:  ``base * 2^attempt + uniform(0, base)``
          where *base* = 0.5 s.
        - Retriable conditions: connection errors and any HTTP status the
          provider's normaliser classifies as transient.  The authoritative
          retriable-HTTP set is defined per provider -- consult
          ``openai_stream._RETRIABLE_HTTP`` or ``xai_stream._RETRIABLE_STATUS``
          for representative examples.  This layer simply honours the
          ``retriable`` flag carried on the incoming ``TurnError``.
        - Non-retriable: any ``TurnError`` with ``retriable=False``,
          including auth failures, user aborts, and 4xx client errors; and
          a 429 while ``RESEND_RATE_LIMIT_ON_SAME_KEY`` is off (keyrot-a).
        - Google quota 429s (modeldefaults-c1, Q2/Q3): per-day never re-sent;
          per-minute with a named wait <= 60 s re-sent at most once after that
          exact wait with a plain notice; wait > 60 s or none is final. A key
          previously refused with a cap or day exhaustion is paced by
          ``quota_pace`` before sending. Other providers are untouched.

    On final failure or a non-retriable error, the ``TurnError`` is
    **yielded** (not raised) so the caller's ``async for`` terminates
    cleanly.

    If the stream starts but breaks mid-flight, that counts as one
    attempt; the retry restarts the full stream from the beginning.

    slowwait: each attempt runs inside ``first_word_watch.watch`` -- until
    its first event the person sees ``ProviderWaiting`` and a Stop ends the
    wait; past the ceiling one non-retriable ``provider_no_start`` error.

    stopall-a: a Stop during the pause between attempts ends it at once and
    no further attempt is sent (``turn_cancel.sleep``).
    """
    last_error: TurnError | None = None
    session = getattr(context, "session_id", "") or ""
    pacer = quota_pace.default_pacer()
    google_single = (
        _is_google_context(context)
        and getattr(context, "key_pool", None) is None
        and bool(getattr(context, "api_key", ""))
    )
    api_key = getattr(context, "api_key", "") or ""
    model_id = getattr(getattr(context, "model_config", None), "model_id", "") or ""

    if google_single:
        while True:
            decision = pacer.claim_slot(api_key, model_id)
            if decision.action == "send":
                break
            if decision.action == "block":
                yield TurnError(
                    code="rate_limited",
                    message=decision.message,
                    retriable=False,
                    status=429,
                )
                return
            yield ModelNotice(text=decision.message)
            if await turn_cancel.sleep(decision.wait_s, session):
                return  # Stop during pacing wait: no send

    quota_retried = False
    for attempt in range(max_attempts):
        refused = False
        if attempt:
            # refusalnotice RN-1 (F3): tell the turn handler to forget the
            # thrown-away attempt before the new one streams.
            yield StreamRestarted(attempt=attempt + 1)
        try:
            # Closed with the send, so the watch's pending pull and the
            # provider request never wait on a finalizer (fix round 1).
            got_event = False
            async with contextlib.aclosing(first_word_watch.watch(fn, context)) as events:
                async for event in events:
                    got_event = True
                    refused = refused or isinstance(event, ModelRefusal)
                    yield event
            if got_event and not refused and not turn_cancel.stopped(session):
                _clear_plan_fact_on_success(context)
            return  # Stream completed without error
        except TurnError as err:
            last_error = err

            if refused:
                # refusalnotice RN-1: the provider already declined this
                # request. Sending it again would be a retry nobody chose
                # (and may bill twice); the refusal stands as the answer.
                _log.info("stream broke after a refusal; not re-sending")
                return

            # On the last attempt no re-send follows, so a quota wait is final.
            q_action, q_wait, q_msg = _google_quota_action(
                err, context, quota_retried or attempt >= max_attempts - 1, pacer,
            )
            if q_action == "zero_final":
                yield TurnError(
                    "model_not_on_plan", q_msg, False,
                    err.upstream_body, err.status, err.retry_after_s,
                )
                return
            if q_action == "final":
                yield TurnError(
                    err.code, q_msg, False,
                    err.upstream_body, err.status, err.retry_after_s,
                )
                return
            if q_action == "retry":
                yield ModelNotice(text=q_msg)
                if await turn_cancel.sleep(q_wait, session):
                    return  # Stop during Google quota wait: no send
                quota_retried = True
                if google_single:
                    pacer.record_send(api_key, model_id)
                continue

            if not err.retriable or _rate_limit_not_resent(err):
                yield err
                return

            if attempt >= max_attempts - 1:
                break  # Exhausted -- fall through to yield

            wait = _BACKOFF_BASE * (2 ** attempt) + random.uniform(
                0, _BACKOFF_BASE,
            )
            _log.warning(
                "Transient failure on attempt %d/%d (code=%s), "
                "retrying in %.2fs: %s",
                attempt + 1,
                max_attempts,
                err.code,
                wait,
                err.message,
            )
            if await turn_cancel.sleep(wait, session):
                return  # Stop during the pause: no further attempt
        except Exception as exc:
            # modeldefaults-c2 (R2): pool sends wrap key-specific TurnErrors in
            # _KeyLimit before _retry_on_transient sees them; learn for THIS
            # bound pool member only, then let key_pool_stream rotate.
            wrapped = getattr(exc, "err", None)
            if isinstance(wrapped, TurnError) and not refused:
                _learn_zero_plan_fact(wrapped, context)
            raise

    # All attempts exhausted -- surface the last error
    if last_error is not None:
        yield last_error
