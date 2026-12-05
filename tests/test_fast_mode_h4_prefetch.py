"""
Tests: Fast-mode H4 prefetch cooperative-cancel pattern (Sprint 1M Slice 0B F2).

Coverage:
  H4.1 -- start_prefetch returns None (sentinel) when fast mode is inactive at issue time.
  H4.2 -- start_prefetch returns a live handle when fast mode is active.
  H4.3 -- consume_prefetch returns the underlying stream (coroutine result).
  H4.4 -- cancel_prefetch cancels the underlying asyncio.Task cleanly.
  H4.5 -- a 429 RateLimitError raised during the prefetch body invokes
          notify_fast_mode_rejected() exactly once, even if the same handle is
          later passed to consume_prefetch (no double-invocation guarantee).

Design intent:
  The prefetch primitive issues a speculative fast-mode call early.  The consumer
  either calls consume_prefetch(handle) -> stream (speculation paid off) or
  cancel_prefetch(handle) -> None (speculation was wrong, cancel cleanly).

  Cooperative-cancel uses asyncio.Task.cancel().  The single-invocation guarantee
  for the 429 hook is enforced by a per-handle flag inside the FastModePrefetchHandle.
"""

from __future__ import annotations

import asyncio
import gc
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# Module under test
from server.engine_rebuild.fast_mode import (
    reset_fast_mode_cooldown,
)
from server.engine_rebuild.fast_mode_prefetch import (
    FastModePrefetchHandle,
    cancel_prefetch,
    consume_prefetch,
    start_prefetch,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _reset_cooldown_after_each():
    """Clear any module-level fast-mode cooldown before and after every test."""
    reset_fast_mode_cooldown()
    yield
    reset_fast_mode_cooldown()


# ---------------------------------------------------------------------------
# H4.1 -- start_prefetch returns None when fast mode is inactive
# ---------------------------------------------------------------------------

class TestStartPrefetchGate:

    def test_returns_none_when_fast_mode_inactive_no_env(self) -> None:
        """When HYPERRELAY_FAST_MODE is not set, start_prefetch must return None."""
        async def _inner() -> None:
            with patch.dict("os.environ", {}, clear=False):
                import os
                os.environ.pop("HYPERRELAY_FAST_MODE", None)
                handle = await start_prefetch(
                    model_id="claude-sonnet-4-6",
                    call_factory=AsyncMock(return_value=MagicMock()),
                )
                assert handle is None

        asyncio.run(_inner())

    def test_returns_none_when_fast_mode_suppressed(self) -> None:
        """When HYPERRELAY_DISABLE_FAST_MODE=1, start_prefetch must return None."""
        async def _inner() -> None:
            with patch.dict(
                "os.environ",
                {"HYPERRELAY_FAST_MODE": "1", "HYPERRELAY_DISABLE_FAST_MODE": "1"},
            ):
                handle = await start_prefetch(
                    model_id="claude-sonnet-4-6",
                    call_factory=AsyncMock(return_value=MagicMock()),
                )
                assert handle is None

        asyncio.run(_inner())

    def test_returns_none_when_model_ineligible(self) -> None:
        """Non-Claude model_id must cause start_prefetch to return None."""
        async def _inner() -> None:
            with patch.dict("os.environ", {"HYPERRELAY_FAST_MODE": "1"}):
                import os
                os.environ.pop("HYPERRELAY_DISABLE_FAST_MODE", None)
                handle = await start_prefetch(
                    model_id="gpt-4o",
                    call_factory=AsyncMock(return_value=MagicMock()),
                )
                assert handle is None

        asyncio.run(_inner())

    def test_returns_none_during_cooldown(self) -> None:
        """When a 429 cooldown is active, start_prefetch must return None."""
        from server.engine_rebuild.fast_mode import notify_fast_mode_rejected

        async def _inner() -> None:
            with patch.dict("os.environ", {"HYPERRELAY_FAST_MODE": "1"}):
                import os
                os.environ.pop("HYPERRELAY_DISABLE_FAST_MODE", None)
                notify_fast_mode_rejected()  # activate cooldown
                handle = await start_prefetch(
                    model_id="claude-sonnet-4-6",
                    call_factory=AsyncMock(return_value=MagicMock()),
                )
                assert handle is None

        asyncio.run(_inner())


# ---------------------------------------------------------------------------
# H4.2 -- start_prefetch returns a live handle when fast mode is active
# ---------------------------------------------------------------------------

class TestStartPrefetchIssuance:

    def test_returns_handle_when_active(self) -> None:
        """When fast mode is active and model is eligible, start_prefetch must return a handle."""
        async def _inner() -> None:
            with patch.dict("os.environ", {"HYPERRELAY_FAST_MODE": "1"}):
                import os
                os.environ.pop("HYPERRELAY_DISABLE_FAST_MODE", None)
                factory = AsyncMock(return_value=MagicMock())
                handle = await start_prefetch(
                    model_id="claude-sonnet-4-6",
                    call_factory=factory,
                )
                assert handle is not None
                assert isinstance(handle, FastModePrefetchHandle)
                # Clean up -- cancel so we don't leave dangling tasks
                await cancel_prefetch(handle)

        asyncio.run(_inner())

    def test_handle_has_underlying_task(self) -> None:
        """The returned handle must expose an asyncio.Task (or a wrapped future)."""
        async def _inner() -> None:
            with patch.dict("os.environ", {"HYPERRELAY_FAST_MODE": "1"}):
                import os
                os.environ.pop("HYPERRELAY_DISABLE_FAST_MODE", None)
                factory = AsyncMock(return_value=MagicMock())
                handle = await start_prefetch(
                    model_id="claude-sonnet-4-6",
                    call_factory=factory,
                )
                assert handle is not None
                assert handle.task is not None
                assert isinstance(handle.task, asyncio.Task)
                await cancel_prefetch(handle)

        asyncio.run(_inner())

    def test_call_factory_called_exactly_once(self) -> None:
        """start_prefetch must invoke the call_factory exactly once per handle."""
        async def _inner() -> None:
            with patch.dict("os.environ", {"HYPERRELAY_FAST_MODE": "1"}):
                import os
                os.environ.pop("HYPERRELAY_DISABLE_FAST_MODE", None)
                factory = AsyncMock(return_value=MagicMock())
                handle = await start_prefetch(
                    model_id="claude-sonnet-4-6",
                    call_factory=factory,
                )
                assert handle is not None
                # Allow the task to run
                await asyncio.sleep(0)
                assert factory.call_count == 1
                await cancel_prefetch(handle)

        asyncio.run(_inner())


# ---------------------------------------------------------------------------
# H4.3 -- consume_prefetch returns the underlying stream
# ---------------------------------------------------------------------------

class TestConsumePrefetch:

    def test_consume_returns_stream_result(self) -> None:
        """consume_prefetch must await the prefetch task and return its result."""
        async def _inner() -> None:
            expected_stream = MagicMock(name="mock_stream")

            async def factory() -> object:
                return expected_stream

            with patch.dict("os.environ", {"HYPERRELAY_FAST_MODE": "1"}):
                import os
                os.environ.pop("HYPERRELAY_DISABLE_FAST_MODE", None)
                handle = await start_prefetch(
                    model_id="claude-sonnet-4-6",
                    call_factory=factory,
                )
                assert handle is not None
                result = await consume_prefetch(handle)
                assert result is expected_stream

        asyncio.run(_inner())

    def test_consume_none_handle_returns_none(self) -> None:
        """consume_prefetch(None) must return None gracefully (caller fell through)."""
        async def _inner() -> None:
            result = await consume_prefetch(None)
            assert result is None

        asyncio.run(_inner())


# ---------------------------------------------------------------------------
# H4.4 -- cancel_prefetch cancels the underlying asyncio.Task cleanly
# ---------------------------------------------------------------------------

class TestCancelPrefetch:

    def test_cancel_cancels_underlying_task(self) -> None:
        """cancel_prefetch must cancel the asyncio.Task so it does not run to completion."""
        async def _inner() -> None:
            task_ran = False

            async def factory() -> object:
                nonlocal task_ran
                await asyncio.sleep(10)  # long-running -- should be cancelled before this returns
                task_ran = True
                return MagicMock()

            with patch.dict("os.environ", {"HYPERRELAY_FAST_MODE": "1"}):
                import os
                os.environ.pop("HYPERRELAY_DISABLE_FAST_MODE", None)
                handle = await start_prefetch(
                    model_id="claude-sonnet-4-6",
                    call_factory=factory,
                )
                assert handle is not None
                await cancel_prefetch(handle)
                # Allow event loop to process the cancellation
                await asyncio.sleep(0)
                assert handle.task.cancelled()
                assert task_ran is False

        asyncio.run(_inner())

    def test_cancel_none_handle_is_noop(self) -> None:
        """cancel_prefetch(None) must be a silent no-op (consumer fell through to None)."""
        async def _inner() -> None:
            await cancel_prefetch(None)  # must not raise

        asyncio.run(_inner())

    def test_cancel_already_done_task_is_safe(self) -> None:
        """cancel_prefetch on an already-completed handle must not raise."""
        async def _inner() -> None:
            async def factory() -> object:
                return MagicMock()

            with patch.dict("os.environ", {"HYPERRELAY_FAST_MODE": "1"}):
                import os
                os.environ.pop("HYPERRELAY_DISABLE_FAST_MODE", None)
                handle = await start_prefetch(
                    model_id="claude-sonnet-4-6",
                    call_factory=factory,
                )
                assert handle is not None
                # Consume first so the task is done
                await consume_prefetch(handle)
                # Now cancel the already-done handle -- must not raise
                await cancel_prefetch(handle)

        asyncio.run(_inner())


# ---------------------------------------------------------------------------
# H4.5 -- 429 during prefetch invokes notify_fast_mode_rejected() exactly once
# ---------------------------------------------------------------------------

class TestPrefetch429SingleInvocation:

    def test_429_in_factory_invokes_cooldown_exactly_once(self) -> None:
        """When the prefetch call_factory raises a 429-shaped error, the cooldown
        hook must be invoked exactly once -- and NOT again if consume_prefetch
        is subsequently called on the same (failed) handle."""
        import anthropic

        async def _inner() -> None:
            exc = anthropic.RateLimitError(
                message="rate limited",
                response=MagicMock(status_code=429, headers={}),
                body={"type": "error", "error": {"type": "rate_limit_error"}},
            )

            async def factory() -> object:
                raise exc

            with patch.dict("os.environ", {"HYPERRELAY_FAST_MODE": "1"}):
                import os
                os.environ.pop("HYPERRELAY_DISABLE_FAST_MODE", None)
                with patch(
                    "server.engine_rebuild.fast_mode_prefetch.notify_fast_mode_rejected"
                ) as mock_notify:
                    handle = await start_prefetch(
                        model_id="claude-sonnet-4-6",
                        call_factory=factory,
                    )
                    assert handle is not None

                    # consume_prefetch should propagate the error AND ensure exactly-once
                    with pytest.raises(anthropic.RateLimitError):
                        await consume_prefetch(handle)

                    assert mock_notify.call_count == 1, (
                        f"notify_fast_mode_rejected called {mock_notify.call_count} times, expected exactly 1"
                    )

                    # Attempting a second consume must NOT invoke the hook again
                    # (handle is already exhausted; just returns None or raises immediately)
                    try:
                        await consume_prefetch(handle)
                    except Exception:
                        pass  # we don't care about the second call's exception
                    # Still exactly one invocation
                    assert mock_notify.call_count == 1

        asyncio.run(_inner())

    def test_cancel_after_429_does_not_double_invoke_cooldown(self) -> None:
        """cancel_prefetch on a 429-failed handle must NOT invoke the cooldown hook again."""
        import anthropic

        async def _inner() -> None:
            exc = anthropic.RateLimitError(
                message="rate limited",
                response=MagicMock(status_code=429, headers={}),
                body={"type": "error", "error": {"type": "rate_limit_error"}},
            )

            async def factory() -> object:
                raise exc

            with patch.dict("os.environ", {"HYPERRELAY_FAST_MODE": "1"}):
                import os
                os.environ.pop("HYPERRELAY_DISABLE_FAST_MODE", None)
                with patch(
                    "server.engine_rebuild.fast_mode_prefetch.notify_fast_mode_rejected"
                ) as mock_notify:
                    handle = await start_prefetch(
                        model_id="claude-sonnet-4-6",
                        call_factory=factory,
                    )
                    assert handle is not None

                    # Let the factory run and fail (give event loop a turn)
                    await asyncio.sleep(0)

                    # cancel_prefetch is safe regardless of task state.
                    # For an already-done task (the typical 429 path), the else branch
                    # calls task.exception() to drain the stored exception and prevent
                    # the asyncio "task exception was never retrieved" GC warning.
                    await cancel_prefetch(handle)

                    # Hook invocation count: either 0 (cancel path) or 1 (factory path)
                    # but NOT 2 (double-invocation is the defect we're preventing).
                    assert mock_notify.call_count <= 1, (
                        f"notify_fast_mode_rejected called {mock_notify.call_count} times (>1 = double-invoke defect)"
                    )

        asyncio.run(_inner())


# ---------------------------------------------------------------------------
# H4.6 -- cancel_prefetch drains stored exception on already-done task (regression)
# ---------------------------------------------------------------------------

class TestCancelPrefetchExceptionDrain:
    """Regression guard for the already-done task GC-warning defect (CQ review on 9ec4b8e).

    When a prefetch task fails BEFORE cancel_prefetch is called (the dominant 429 path),
    the task is already done at call time.  The else branch must call task.exception()
    to mark the stored exception as retrieved so asyncio does NOT emit a
    "task exception was never retrieved" warning when the Task object is GC'd.
    """

    def test_cancel_prefetch_drains_exception_on_already_done_task(self) -> None:
        """No asyncio 'never retrieved' warning emitted after cancel on a failed done task."""

        captured_contexts: list[dict] = []

        async def _inner() -> None:
            # Use a plain RuntimeError -- any stored exception triggers the GC warning.
            async def factory() -> object:
                raise RuntimeError("simulated prefetch failure")

            with patch.dict("os.environ", {"HYPERRELAY_FAST_MODE": "1"}):
                import os
                os.environ.pop("HYPERRELAY_DISABLE_FAST_MODE", None)
                handle = await start_prefetch(
                    model_id="claude-sonnet-4-6",
                    call_factory=factory,
                )
                assert handle is not None

                # Yield to the event loop so the task runs to completion (raises).
                await asyncio.sleep(0)
                assert handle.task.done(), "task must be done before cancel to exercise the else branch"

                # cancel_prefetch must drain the stored exception via the else branch.
                await cancel_prefetch(handle)

        loop = asyncio.new_event_loop()
        loop.set_exception_handler(lambda _loop, context: captured_contexts.append(context))
        try:
            loop.run_until_complete(_inner())
            # Force GC to trigger asyncio's Task.__del__ check on any undrained exceptions.
            gc.collect()
        finally:
            loop.close()

        # Assert no "task exception was never retrieved" message surfaced.
        never_retrieved = [
            c for c in captured_contexts
            if "never retrieved" in (c.get("message") or "")
        ]
        assert never_retrieved == [], (
            f"asyncio emitted 'never retrieved' warning(s) -- else branch failed to drain: {never_retrieved}"
        )
