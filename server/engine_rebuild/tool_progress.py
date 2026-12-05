"""tool_progress.py -- a running command's output, sent to the page while it runs.

Plan: docs/PLANS/ide-product/2026-11-26-liveout-every-command-says-what-it-does-and-shows-output-live.md
(Part b, B2-B5; job liveout-b1).
Guide: docs/Master-Project-Guide/rebuild/backend/tools/shell-provider.md ("Live output").

Why: a command's output reached the page only when the command ended, so a
40-minute build looked frozen for 40 minutes.

What: one ``ProgressHub`` per turn (the route makes it, ``with_hub``; it rides
``ToolContext.progress``). A command tool's reader threads write what they read
into it (``sink``); the agent runner, while it waits for a call, drains it every
``PUMP_S`` (``pump``) and yields the drained text as ``ToolOutputDelta`` events
and, every ``TICK_S`` while a call runs, a ``ToolRunning`` tick. Per drain, per
call and stream, at most ``LIVE_CAP_BYTES`` go out -- the newest -- and
``skipped`` counts the rest, so a flooding command cannot take the memory or the
wire. When the call ends the hub is drained once more BEFORE its result is used,
so every line of a call is sent before its result, and a line printed after that
(a process the command left behind) is dropped.

Live output is a view: best effort, never saved into the reply or the chat
(the route writes these events and never folds them into the parts), never read
by the model, a permission wall or a fingerprint. A hub that fails never fails a
call: the fault is logged once and live events stop for the rest of the turn.
A failed write of a live event never ends the turn by itself (``write_live``).
"""
from __future__ import annotations

import asyncio
import collections
import contextlib
import dataclasses
import logging
import threading
import time
from collections.abc import AsyncIterator, Callable
from typing import Any, ClassVar, Optional

__all__ = [
    "LIVE_CAP_BYTES", "LIVE_EVENTS", "PUMP_S", "ProgressHub", "TICK_S", "ToolOutputDelta",
    "ToolRunning", "hub_of", "pump", "running", "sink", "with_hub", "write_live",
]

_log = logging.getLogger(__name__)

#: How often the runner drains the hub while it waits for a call.
PUMP_S: float = 0.25
#: How often a running call says it is still running.
TICK_S: float = 10.0
#: The most of one call's stream sent per drain: the newest bytes.
LIVE_CAP_BYTES: int = 16 * 1024

_STREAMS = ("stdout", "stderr")
_ENC = "utf-8"
_ERR = "surrogatepass"      # counts any str in bytes; never raises on a lone surrogate


@dataclasses.dataclass(frozen=True)
class ToolOutputDelta:
    """What a running call printed since the last drain.

    Fields:
        tool_use_id -- the call it belongs to
        stream      -- "stdout" or "stderr"
        text        -- the newest text, at most ``LIVE_CAP_BYTES`` of UTF-8;
                       carriage returns and colour codes kept (the pane draws them)
        seq         -- the call's delta number, 1 first, across both streams
        skipped     -- bytes (of the decoded text, as UTF-8) since the last drain and not sent live
                       (they are all in the final result)
    """
    tool_use_id: str
    stream: str
    text: str
    seq: int
    skipped: int

    WIRE: ClassVar[dict[str, Any]] = {
        "wire_name": "tool_output_delta",
        "payload_schema": {"type": "object", "properties": {
            "tool_use_id": {"type": "string"}, "stream": {"type": "string"},
            "text": {"type": "string"}, "seq": {"type": "integer"},
            "skipped": {"type": "integer"}},
            "required": ["tool_use_id", "stream", "text", "seq", "skipped"]},
        "description": ("liveout-b1: what a running command printed since the last drain "
                        "(newest 16 KB per call and stream; skipped = UTF-8 bytes of decoded text not sent live). "
                        "Always before the call's tool_result. Shown, never saved."),
    }


@dataclasses.dataclass(frozen=True)
class ToolRunning:
    """A call is still running (every ``TICK_S``).

    Fields:
        tool_use_id -- the call
        elapsed_ms  -- milliseconds since the call started (the server's
                       monotonic clock)
    """
    tool_use_id: str
    elapsed_ms: int

    WIRE: ClassVar[dict[str, Any]] = {
        "wire_name": "tool_running",
        "payload_schema": {"type": "object", "properties": {
            "tool_use_id": {"type": "string"}, "elapsed_ms": {"type": "integer"}},
            "required": ["tool_use_id", "elapsed_ms"]},
        "description": ("liveout-b1: a call is still running, elapsed_ms since it began; "
                        "sent every 10 s while it runs. Shown, never saved."),
    }


#: The live events: written to the page, never folded into the reply's parts.
LIVE_EVENTS = (ToolOutputDelta, ToolRunning)


class _Buffer:
    """One call's stream since the last drain: the newest ``LIVE_CAP_BYTES``."""

    __slots__ = ("parts", "nbytes", "skipped")

    def __init__(self) -> None:
        self.parts: collections.deque = collections.deque()   # (text, nbytes)
        self.nbytes = 0
        self.skipped = 0

    def add(self, text: str) -> None:
        n = len(text.encode(_ENC, _ERR))
        self.parts.append((text, n))
        self.nbytes += n
        while self.nbytes > LIVE_CAP_BYTES:
            first, size = self.parts[0]
            excess = self.nbytes - LIVE_CAP_BYTES
            if size <= excess:
                self.parts.popleft()
                cut = size
            else:
                raw = first.encode(_ENC, _ERR)[excess:]
                lead = 0
                while lead < len(raw) and raw[lead] & 0xC0 == 0x80:
                    lead += 1                       # never start inside a character
                kept = raw[lead:]
                self.parts[0] = (kept.decode(_ENC, _ERR), len(kept))
                cut = size - len(kept)
            self.nbytes -= cut
            self.skipped += cut


class ProgressHub:
    """The turn's live-output channel: written from tool threads, drained by
    the runner. Thread-safe (one lock). ``clock`` is injectable for tests."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._bufs: dict[tuple[str, str], _Buffer] = {}
        self._seq: dict[str, int] = {}
        self._running: dict[str, list] = {}       # id -> [started, last tick]
        self._ended: set[str] = set()              # ended, not yet drained
        self._closed: set[str] = set()             # drained after its end: never sent again
        self.stopped = False

    def emit(self, tool_use_id: str, stream: str, text: str) -> None:
        """Add what a call printed. Ignored once the hub is stopped, for a call
        already finished and drained, for an unknown stream, or for no text."""
        if self.stopped or not text or not isinstance(text, str) or stream not in _STREAMS:
            return
        with self._lock:
            if tool_use_id in self._closed:
                return
            self._bufs.setdefault((tool_use_id, stream), _Buffer()).add(text)

    def drain(self) -> list[ToolOutputDelta]:
        """Everything printed since the last drain, one delta per call and
        stream; a call that has ended is closed by the drain after its end."""
        with self._lock:
            bufs, self._bufs = self._bufs, {}
            out = []
            for (call, stream), buf in bufs.items():
                if not buf.parts:
                    continue
                self._seq[call] = self._seq.get(call, 0) + 1
                out.append(ToolOutputDelta(tool_use_id=call, stream=stream,
                                           text="".join(t for t, _n in buf.parts),
                                           seq=self._seq[call], skipped=buf.skipped))
            self._closed |= self._ended
            self._ended = set()
            return out

    def ticks(self) -> list[ToolRunning]:
        """A ``ToolRunning`` for each running call last ticked ``TICK_S`` ago."""
        with self._lock:
            now, out = self._clock(), []
            for call, rec in self._running.items():
                if now - rec[1] >= TICK_S:
                    rec[1] = now
                    out.append(ToolRunning(tool_use_id=call,
                                           elapsed_ms=int(round((now - rec[0]) * 1000))))
            return out

    @contextlib.contextmanager
    def running(self, tool_use_id: str):
        """Mark *tool_use_id* running for the block (its ticks; the drain after
        its end closes it). The same id may run again (an approved re-run)."""
        with self._lock:
            now = self._clock()
            self._running[tool_use_id] = [now, now]
            self._closed.discard(tool_use_id)
            self._ended.discard(tool_use_id)
        try:
            yield self
        finally:
            with self._lock:
                self._running.pop(tool_use_id, None)
                self._ended.add(tool_use_id)

    def stop(self) -> None:
        """Live events off for the rest of the turn (a fault, logged once)."""
        self.stopped = True
        with self._lock:
            self._bufs = {}
            self._running = {}


def hub_of(ctx: Any) -> Optional[ProgressHub]:
    """The turn's hub on *ctx*, or None (no hub, or a stand-in that is not one)."""
    hub = getattr(ctx, "progress", None)
    return hub if isinstance(hub, ProgressHub) else None


def sink(ctx: Any) -> Optional[Callable[[str, str], None]]:
    """The ``on_output`` a command tool hands ``run_command``: what it reads,
    into the turn's hub under this call's id. None with no hub or no call id."""
    hub, call = hub_of(ctx), getattr(ctx, "tool_use_id", "")
    if hub is None or not call or not isinstance(call, str):
        return None

    def out(stream: str, text: str) -> None:
        try:
            hub.emit(call, stream, text)
        except Exception:
            _log.warning("live output: the hub failed; live events are off for this turn",
                         exc_info=True)
            hub.stop()
            raise                           # the reader drops its live copy; the command goes on
    return out


def running(hub: Optional[ProgressHub], tool_use_id: str):
    """``hub.running(tool_use_id)``, or nothing when there is no hub."""
    return hub.running(tool_use_id) if hub is not None else contextlib.nullcontext()


def with_hub(ctx: Any) -> Any:
    """*ctx* carrying a fresh hub for this turn (unchanged when it has one, or
    is not a ToolContext)."""
    if getattr(ctx, "progress", None) is not None or not dataclasses.is_dataclass(ctx) \
            or isinstance(ctx, type) or "progress" not in {f.name for f in dataclasses.fields(ctx)}:
        return ctx
    return dataclasses.replace(ctx, progress=ProgressHub())


def _take(hub: ProgressHub, *, ticks: bool) -> list:
    if hub.stopped:
        return []
    try:
        return [*hub.drain(), *(hub.ticks() if ticks else ())]
    except Exception:
        _log.warning("live output: the hub failed; live events are off for this turn",
                     exc_info=True)
        hub.stop()
        return []


async def pump(task: "asyncio.Future", hub: Optional[ProgressHub]) -> AsyncIterator[Any]:
    """Wait for *task* (a call, or a batch of calls), yielding the hub's live
    events every ``PUMP_S`` while it runs and its last ones once it is done --
    before the caller reads ``task.result()``. With no hub it only waits. If
    the wait itself is cut (a Stop's cancel, a closed generator) the task is
    cancelled with it, as an awaited call was."""
    try:
        while not task.done():
            await asyncio.wait({task}, timeout=PUMP_S if hub is not None else None)
            if task.done():
                break
            for ev in _take(hub, ticks=True):
                yield ev
        if hub is not None:
            for ev in _take(hub, ticks=False):
                yield ev
    finally:
        if not task.done():
            task.cancel()


def write_live(wfile: Any, event: Any) -> bool:
    """Write one live event to the page; False when the write failed (the
    route then sends no more live events, and the turn goes on)."""
    from server.engine_rebuild.sse_format import format_sse_event
    try:
        wfile.write(format_sse_event(event).encode("utf-8"))
        wfile.flush()
        return True
    except Exception:
        _log.debug("live output: a live write failed; live events stop", exc_info=True)
        return False
