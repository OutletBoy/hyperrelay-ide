"""
Rebuild Prompt Engine -- Fast Mode H4 Prefetch Cooperative-Cancel Primitive
============================================================================
Provides a cooperative-cancel prefetch surface for the fast-mode subsystem.

When the agent loop has high confidence that a fast-mode-eligible turn is
imminent, it can issue a speculative fast-mode call early via start_prefetch().
The call runs as a background asyncio.Task.  The consumer then either:
  - calls consume_prefetch(handle) -> stream  -- speculation paid off, absorb result
  - calls cancel_prefetch(handle) -> None     -- speculation was wrong, abort cleanly

This separation keeps latency wins from speculative calls while giving callers
a clean escape path when the speculation does not pan out.

Eligibility gate:
  start_prefetch() checks is_fast_mode_active(model_id) at issue time.  If fast
  mode is inactive (suppression env, cooldown, ineligible model), the function
  returns None and the consumer falls through to the normal non-prefetch path.

Single-invocation guarantee:
  If the prefetch call raises an Anthropic RateLimitError, notify_fast_mode_rejected()
  is called exactly once inside the task body.  A per-handle flag prevents any
  second invocation from a subsequent consume_prefetch() or cancel_prefetch() call.

Architecture note (Option B):
  This module is a sibling to fast_mode.py rather than an extension of it.
  fast_mode.py is stdlib-only (os + time); introducing asyncio.Task lifecycle
  management there would mix orthogonal concerns.  This module imports the
  detection and cooldown hook it needs from fast_mode.py and adds the async
  lifecycle layer on top.

Dependencies: asyncio, typing (stdlib); fast_mode (internal).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable, TypeVar

try:
    import anthropic as _anthropic_mod
    _HAS_ANTHROPIC = True
except ImportError:  # pragma: no cover
    _HAS_ANTHROPIC = False

from server.engine_rebuild.fast_mode import (
    is_fast_mode_active,
    notify_fast_mode_rejected,
)

log = logging.getLogger(__name__)

T = TypeVar("T")

# Type alias: a zero-argument async callable that produces a stream (or any object)
CallFactory = Callable[[], Awaitable[T]]


# ---------------------------------------------------------------------------
# Public data structure
# ---------------------------------------------------------------------------

class FastModePrefetchHandle:
    """Wraps an in-flight asyncio.Task representing a speculative fast-mode call.

    Consumers must call consume_prefetch() or cancel_prefetch() exactly once
    per handle.  Calling neither leaks a background task.

    Attributes:
        task:  The underlying asyncio.Task.  Exposed for test introspection.
    """

    __slots__ = ("task", "_rejection_notified")

    def __init__(self, task: asyncio.Task) -> None:  # type: ignore[type-arg]
        self.task = task
        # Per-handle guard -- ensures notify_fast_mode_rejected() fires at most once
        # for the RateLimitError path, regardless of how many times consume/cancel
        # is called on a failed handle.
        self._rejection_notified: bool = False


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def start_prefetch(
    model_id: str,
    call_factory: CallFactory,  # type: ignore[type-arg]
) -> FastModePrefetchHandle | None:
    """Issue a speculative fast-mode call and return a cancellable handle.

    The call is wrapped in an asyncio.Task so it runs concurrently with the
    caller.  If fast mode is not currently active for *model_id*, no task is
    created and None is returned -- the caller should fall through to its
    normal (non-prefetch) path.

    Args:
        model_id:     The model identifier for the upcoming turn.  Used by the
                      eligibility gate (is_fast_mode_active).
        call_factory: A zero-argument async callable that, when awaited, returns
                      the stream (or other object) the consumer needs.  The factory
                      is called exactly once inside the background task.

    Returns:
        A FastModePrefetchHandle when fast mode is active and the task was created.
        None when fast mode is inactive (caller must use the normal code path).
    """
    if not is_fast_mode_active(model_id=model_id):
        return None

    handle: FastModePrefetchHandle

    async def _prefetch_body() -> object:
        """Run the call_factory; intercept RateLimitError for the cooldown hook."""
        try:
            return await call_factory()
        except Exception as exc:
            # Intercept Anthropic RateLimitError and fire the cooldown hook.
            # The per-handle flag prevents double-invocation if the same failed
            # handle is later passed to consume_prefetch().
            if (
                _HAS_ANTHROPIC
                and isinstance(exc, _anthropic_mod.RateLimitError)
                and not handle._rejection_notified
            ):
                handle._rejection_notified = True
                notify_fast_mode_rejected()
                log.debug(
                    "fast_mode_prefetch: RateLimitError during prefetch -- "
                    "cooldown activated; notify_fast_mode_rejected invoked once."
                )
            raise

    task: asyncio.Task = asyncio.create_task(_prefetch_body())  # type: ignore[type-arg]
    handle = FastModePrefetchHandle(task=task)
    return handle


async def consume_prefetch(
    handle: FastModePrefetchHandle | None,
) -> object:
    """Await the prefetch task and return its result.

    If *handle* is None (caller received None from start_prefetch), returns
    None immediately so callers can chain the call without a None guard.

    If the prefetch task raised an exception (including a RateLimitError
    already handled by the single-invocation guarantee), the exception is
    re-raised to the caller.  The caller is responsible for any retry logic.

    Args:
        handle: A FastModePrefetchHandle from start_prefetch(), or None.

    Returns:
        The stream (or object) produced by the call_factory, or None when
        handle is None.

    Raises:
        Any exception raised inside the prefetch task body.
    """
    if handle is None:
        return None

    # Await the underlying task; propagates any exception from _prefetch_body.
    return await handle.task


async def cancel_prefetch(
    handle: FastModePrefetchHandle | None,
) -> None:
    """Cancel the prefetch task and suppress any resulting CancelledError.

    Safe to call on:
    - A running handle (task is in-flight; cancellation is requested).
    - An already-completed handle (cancel() is a no-op on a done task).
    - An already-failed handle (same: no-op).
    - None (no-op; matches the None sentinel from start_prefetch).

    This function does NOT call notify_fast_mode_rejected() -- if the task
    failed with a RateLimitError, that hook was already fired once inside the
    task body.  Calling it again here would violate the single-invocation
    guarantee.

    Args:
        handle: A FastModePrefetchHandle from start_prefetch(), or None.
    """
    if handle is None:
        return

    task = handle.task
    if not task.done():
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            # CancelledError: expected when we just cancelled the task.
            # Other exceptions: task may have failed before cancel() was processed;
            # the exception was already handled in _prefetch_body (cooldown hook fired).
            pass
    else:
        # Task already completed (success, failure, or cancelled).
        # Explicitly retrieve any stored exception so asyncio does not emit
        # a "task exception was never retrieved" warning when the Task is GC'd.
        if not task.cancelled():
            try:
                task.exception()
            except Exception:
                # Exception already retrieved by a prior consume_prefetch call,
                # or some other concurrent retrieval -- safe to ignore here.
                pass
