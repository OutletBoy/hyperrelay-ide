"""tool_execute.py -- the dispatcher's execute stage: run a tool off the event loop,
hand it the turn's Stop, and reverse a protected-file tamper on every exit.

Plan: docs/PLANS/ide-chat-experience/2026-10-29-stopall-a-stop-ends-all-server-work.md
(item 3, plan check folds 3-5; job stopall-d).
Guide: docs/Master-Project-Guide/rebuild/backend/tools/tool-dispatcher.md.

Why: ``tool_dispatcher.dispatch_tool_use`` ran ``tool.execute`` in
``asyncio.to_thread`` with nothing that could reach it, so a Stop waited for
a running command to end on its own; and a dispatch cancelled from outside (the
page went away) skipped the post-execute integrity check while the command ran
on.

What: ``execute_tool`` gives the tool its own ``CallStop`` in ``ctx.cancel``:
set when the turn's token is cancelled (the person's Stop) or when this very
dispatch is cancelled from outside. A tool that runs a command or a wait reads
it (``tools/stoppable.py``) and ends. The protected-file check (*verify*) runs
after the tool returned, raised, or -- on a cancel from outside -- after it was
told to stop and given ``SETTLE_S`` to end; then the cancel goes on. A tool
still running then (a slow kill) is checked at ``SETTLE_S`` with its window
kept open, and checked again when its thread really ends, by a watcher thread
-- the event loop that ran it may be closed by then (stopall-d-fix item 4).

Off the loop: the dispatcher's single executor site (``asyncio.to_thread(
tool.execute, ...)``, the confinement conformance tripwire's anchor) starts the
(possibly blocking) synchronous ``execute`` on a thread executor, so a tool
calling ``time.sleep`` or a subprocess cannot stall the loop for every other
dispatched tool. A call with a protected-file window is driven to its end on a
thread of this module's own (``_run_marked``), which marks when it ended: an
asyncio callback would never fire once the pump closed its loop. An ``async
def`` tool's coroutine is awaited after, on the caller's loop; both converge on
a concrete result.
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import inspect
import logging
import threading
from typing import Any, Awaitable, Callable, Optional

from server.engine_rebuild import turn_cancel

__all__ = ["CallStop", "SETTLE_S", "execute_tool", "integrity_check"]

_log = logging.getLogger(__name__)

#: On a cancel from outside, how long the tool gets to end its command before
#: the integrity check runs and the cancel goes on.
SETTLE_S: float = 5.0


class CallStop:
    """One tool call's Stop: the turn's token, or this dispatch cancelled."""

    def __init__(self, turn: Any = None) -> None:
        self._turn = turn
        self._here = threading.Event()

    @property
    def cancelled(self) -> bool:
        return self._here.is_set() or bool(getattr(self._turn, "cancelled", False))

    def set(self) -> None:
        self._here.set()


def integrity_check(window: Any, tool_name: str, session_id: str,
                    keep_open: bool = False) -> str:
    """The dispatcher's post-execute protected-file check (*verify*): verify and
    restore, fully guarded -- an integrity infra error must not corrupt the tool
    result. The tamper notice, or "" (window None / inactive / no tamper).
    ``keep_open``: the tool is still running, so its window stays open."""
    if window is None:
        return ""
    try:
        from server.engine_rebuild.confinement import protected_integrity as _pi
        return _pi.verify_and_restore(window, tool_name, session_id, keep_open=keep_open)
    except Exception:
        _log.warning("protected-integrity post-verify errored", exc_info=True)
        return ""


def _with_stop(ctx: Any) -> tuple[Any, CallStop]:
    stop = CallStop(turn_cancel.current(getattr(ctx, "session_id", None) or None))
    if dataclasses.is_dataclass(ctx) and not isinstance(ctx, type):
        return dataclasses.replace(ctx, cancel=stop), stop
    return ctx, stop                            # a stand-in context: no Stop to hand over


def _run_marked(start: Callable[[Any], Awaitable[Any]], run_ctx: Any,
                ended: threading.Event) -> Any:
    """On a thread of its own: drive ``start(run_ctx)`` -- the dispatcher's
    ``asyncio.to_thread(tool.execute, ...)`` -- to its end, then mark *ended*."""
    try:
        return asyncio.run(start(run_ctx))
    finally:
        ended.set()


def _verify_when_ended(ended: threading.Event, verify: Callable[..., str]) -> None:
    """The check again once the tool's thread really ended (a daemon thread:
    it never holds the server up; the window stays open until then)."""
    def watch() -> None:
        ended.wait()
        verify()

    threading.Thread(target=watch, name="tool-late-verify", daemon=True).start()


async def execute_tool(start: Callable[[Any], Awaitable[Any]], ctx: Any,
                       verify: Callable[..., str], *,
                       watch_end: bool = True) -> tuple[Any, Optional[Exception], str]:
    """Run the tool: ``start(run_ctx)`` is the dispatcher's executor call,
    given the context that carries this call's Stop. (result, None, notice)
    when the tool returned; (None, error, notice) when it raised. *verify* is
    the post-execute protected-file check (``verify(keep_open=True)``: check,
    the window stays open); its notice rides the result. A ``CancelledError``
    from outside stops the tool, runs *verify* -- again when the tool ends, if
    it outlived ``SETTLE_S`` -- and is raised again. ``watch_end=False``: the
    call has no protected-file window, so its end is not watched (the marked
    thread costs a few milliseconds a call)."""
    run_ctx, stop = _with_stop(ctx)
    ended = threading.Event()
    if watch_end:
        work = asyncio.ensure_future(asyncio.to_thread(_run_marked, start, run_ctx, ended))
    else:
        ended.set()                             # nothing to check later: treated as ended
        work = asyncio.ensure_future(start(run_ctx))
    try:
        raw = await asyncio.shield(work)
        if inspect.isawaitable(raw):
            raw = await raw
    except asyncio.CancelledError:
        stop.set()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await asyncio.wait({work}, timeout=SETTLE_S)
        if work.done() and not work.cancelled():
            work.exception()                    # retrieved: never "never retrieved"
        if ended.is_set():
            verify()
        else:                                   # still running: check now, and when it ends
            verify(keep_open=True)
            _verify_when_ended(ended, verify)
        raise
    except Exception as exc:
        return None, exc, verify()
    return raw, None, verify()
