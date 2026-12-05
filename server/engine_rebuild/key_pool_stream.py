"""Rebuild Engine -- one reply sent through a key pool.
=====================================================
keypool-a2 (plan: docs/PLANS/ide-seats-in-the-loop/2026-10-27-keypool-a-the-
pool-and-its-rotation-in-the-engine.md, decisions 2, 6, 7 and 10, folds 1-6).
The rules -- which key, how long a key rests, when the pool pauses -- are
``key_pool_state``; what an error means for a key is ``key_pool_errors``. This
module is the send that obeys them:

* **A key's own limit moves the reply to the next key at once** (points 21,
  33), instead of today's same-key retry (decision 2); a refusal stands as
  the answer and is never re-sent. What the next key does depends on what the
  reply has KEPT so far (keypool-c1b, ``key_pool_continue``): kept text -- from
  this key or an earlier one -- is carried on (``StreamContinued``, the next
  key asked to continue, the seam trimmed); a finished tool call ends the
  model call as ``tool_use`` so the tools run and the next call goes to the
  key the pool picks (plan fold 6); nothing kept (only reasoning, a note or a
  captured block) starts again (``StreamRestarted``, which the turn handler
  turns into ``AttemptDropped``).
* **A provider's passing trouble keeps today's same-key retry** (a 5xx, a
  dropped connection: ``transient``). An error every key would get (a bad
  request, a missing model, a region) ends the reply at once (point 40).
* **While every key rests, the reply waits** and says so with ``KeyWaiting``
  at least once a second; it re-reads the state and the pool each second, so
  a key that comes back (another chat's good answer, a clock jump, a key
  added in Settings) is used at once, and a Stop is seen within a second
  (decision 6: the pump checks Stop only between events).
* **When every key is on its hour wait the reply ends** with one
  ``PoolPaused``: each key's reason and the first key's return time (39).
  Decision 10: no other cap -- each key ends on the hour wait after three
  failing laps. The reply ends FINISHED (keypool-c1c): the turn's stop reason
  is ``pool_paused`` and the route saves the card with it. A Stop while the
  reply waits is read back through ``KeyPoolHandle.stopped_in_wait``: the
  card the route saves, marked stopped by you.
* **A key change is always told** (keypool-c1c item 4): a model call cut on
  its key after a finished tool call ends as ``tool_use``; the turn's next
  model call, when it starts on a different key, sends ``KeyRotated`` first.
* **Continue** (keypool-c1d): ``KeyPoolHandle.resume`` hands the turn's
  first model call a paused reply's saved text. It is sent as kept text from
  the first send (the continue ask, the seam trim), reaches the tool loop's
  history as the call's first captured block, and the page is told with a
  ``StreamContinued``. ``KeyPoolHandle.prefer`` sends that first call to the
  key the person chose, even one still resting (their choice).
* **The key's project travels with it** (decision 7), and every call in the
  turn -- the reply and the tool calls -- reads the key through one accessor,
  ``KeyPoolHandle.bind`` (fold 5).

A single-key send never reaches this module (``api_client._send``). The
loop's own Vertex wait rule (tools/cc-relay/lib) is a different rule set and
is never merged with this one (brief point 21).
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
import math
from typing import Any, AsyncGenerator, Callable, Optional

from server.engine_rebuild import stop_broker, turn_cancel
from server.engine_rebuild.key_pool_continue import (
    CONTINUED_WORDS, KEPT_TOOL, RESUMED_WORDS, AttemptLog, continued_messages,
)
from server.engine_rebuild.key_pool_errors import (
    CANNOT_REACH_MODEL, CREDIT, QUOTA, RATE, REFUSED, KeyErrorVerdict, classify,
)
from server.engine_rebuild.key_pool_state import (
    LAP_FLOOR_S, KeyPoolState, Paused, Ready, Waiting, local_hhmm, paused_message,
)
from server.engine_rebuild.stream_events import (
    ContentBlockCaptured, KeyRotated, KeyWaiting, ModelNotice, PoolPaused, StreamContinued,
    StreamEvent, TurnError,
)
from server.engine_rebuild.turn_handler import StreamRestarted
from server.key_pool_store import GONE, PoolMember, ResolvedPool

_log = logging.getLogger(__name__)

WAIT_TICK_S = 1.0          # the longest the wait goes without an event (decision 6)
_sleep = asyncio.sleep     # a test moves a fake clock instead

# What happened to a key, in the words of the rotation line. One entry per
# key-specific kind of key_pool_errors.KINDS (a test holds the two together).
_LIMIT_WORDS = {
    RATE: "hit its rate limit",
    QUOTA: "is over its usage limit",
    CREDIT: "is out of credit",
    REFUSED: "was turned down by the provider",
    CANNOT_REACH_MODEL: "cannot use this model",
}


# ---------------------------------------------------------------------------
# The pool a send goes through
# ---------------------------------------------------------------------------

class KeyPoolHandle:
    """One send's pool: its keys in the person's order, the shared state, and
    the key this turn is using. ``bind`` is the ONE accessor for the key."""

    def __init__(self, pool: ResolvedPool, state: KeyPoolState,
                 reload: Optional[Callable[[], Any]] = None) -> None:
        if not pool.members:
            raise ValueError("a key pool handle needs at least one key")
        self.pool = pool
        self.state = state
        self._reload = reload
        self._current = self.member(state.current_of(pool.id, self.member_ids())) or pool.members[0]
        # keypool-c1c: the waiting notice while every key rests (None once a
        # send starts), this reply's own rests at that moment, and the key a
        # model call was cut on after a finished tool call (the next call
        # tells the person when it starts on another key).
        self.waiting: Optional[KeyWaiting] = None
        self._wait_rests: dict = {}
        self._cut: Optional[tuple] = None
        # keypool-c1d: a Continue's saved text and the key the person chose,
        # both for the turn's first model call only.
        self._seed = ""
        self._prefer: Optional[str] = None

    def __repr__(self) -> str:   # never a key
        return "KeyPoolHandle(pool=%r, keys=%d, current=%r)" % (
            self.pool.id, len(self.pool.members), self._current.id)

    def member_ids(self) -> list[str]:
        return [m.id for m in self.pool.members]

    def member(self, member_id: Any) -> Optional[PoolMember]:
        return next((m for m in self.pool.members if m.id == member_id), None)

    def current(self) -> PoolMember:
        """The key this turn is using now."""
        return self._current

    def use(self, member: PoolMember) -> None:
        self._current = member

    def bind(self, obj: Any) -> Any:
        """``obj`` -- a TurnContext, AgentLoopConfig or ToolContext -- with
        the current key and that key's own Google Cloud project."""
        return dataclasses.replace(obj, api_key=self._current.api_key,
                                   vertex_project=self._current.vertex_project)

    def refresh(self) -> Optional[str]:
        """Re-read the pool from the roster, so an edit made while a reply
        waits counts. The words for the person when the pool can no longer be
        used; None when it can (or when it cannot be re-read: keep going)."""
        if self._reload is None:
            return None
        try:
            fresh = self._reload()
        except Exception:  # noqa: BLE001 -- a broken re-read keeps the pool it has
            _log.warning("key pool: could not re-read %s", self.pool.id, exc_info=True)
            return None
        if not isinstance(fresh, ResolvedPool) or not fresh.members:
            return str(getattr(fresh, "message", "") or GONE)
        if fresh.provider != self.pool.provider:
            return ("%s now holds keys for another provider. Choose this model's keys again "
                    "in Settings." % fresh.name)
        self.pool = fresh
        self._current = self.member(self._current.id) or fresh.members[0]
        return None

    def resume(self, kept_text: str) -> None:
        """keypool-c1d: the turn's first model call carries on a paused
        reply whose saved text is ``kept_text`` ("" starts it afresh)."""
        self._seed = str(kept_text or "")

    def prefer(self, member_id: Any) -> bool:
        """keypool-c1d: the turn's first model call goes to the key the
        person chose. False (nothing set) when it is not in this pool -- the
        pool as read for this send, so a key removed since is refused."""
        if self.member(member_id) is None:
            return False
        self._prefer = member_id
        return True

    def stopped_in_wait(self) -> Optional[PoolPaused]:
        """The person pressed Stop: when the reply was waiting for a key,
        the pool read NOW as the card's content -- each key's reason and
        return time (the later of the shared state's and this reply's own
        rest), the first return time and the words; None when it was not
        waiting (a Stop at any other moment is today's interrupt)."""
        if self.waiting is None:
            return None
        pool = self.pool
        now = self.state.now()
        snap = self.state.snapshot(pool.id, self.member_ids())
        reasons, backs = [], []
        for m in pool.members:
            entry = snap.get(m.id) or {}
            back = max(entry.get("ready_at") or 0.0, self._wait_rests.get(m.id, 0.0))
            back_at = back if back > now else None
            if back_at is not None:
                backs.append(back_at)
            reasons.append({"id": m.id, "key": m.name, "kind": entry.get("kind", ""), "back_at": back_at})
        first = min(backs) if backs else now + self.waiting.next_try_s
        return PoolPaused(pool.id, pool.name, _stopped_words(pool, first), tuple(reasons), first)


# ---------------------------------------------------------------------------
# One key's attempt
# ---------------------------------------------------------------------------

class _KeyLimit(Exception):
    """A key's own limit, lifted out of the same-key retry. ``log``: what the
    failed attempt kept (``key_pool_continue.AttemptLog``)."""

    def __init__(self, err: TurnError, verdict: KeyErrorVerdict, log: AttemptLog) -> None:
        super().__init__(err.message)
        self.err, self.verdict, self.log = err, verdict, log


def _per_key(fn: Callable[..., AsyncGenerator[StreamEvent, None]], handle: KeyPoolHandle,
             reply: dict) -> Callable[..., AsyncGenerator[StreamEvent, None]]:
    """``fn`` with each error sorted for the pool, run inside today's
    ``_retry_on_transient``: a key's limit leaves the retry (``_KeyLimit``),
    passing trouble stays in it, an every-key error ends at once. Each call
    is one attempt with its own ``AttemptLog`` -- a same-key retry never
    inherits what the dropped attempt showed (keypool-a2 nit 1);
    ``reply["kept"]`` is the text kept from earlier keys."""

    async def attempt(context: Any) -> AsyncGenerator[StreamEvent, None]:
        log = AttemptLog(reply["kept"])
        try:
            async with contextlib.aclosing(fn(context)) as events:   # closed with the attempt
                async for event in events:
                    for out in log.take(event):
                        yield out
        except TurnError as err:
            if log.refused:
                for out in log.settle():
                    yield out
                raise              # today's guard: the refusal stands, nothing is re-sent
            verdict = classify(err, handle.pool.provider)
            if verdict.key_specific:
                for out in log.cut():
                    yield out
                raise _KeyLimit(err, verdict, log) from err
            for out in log.settle():
                yield out
            if verdict.transient or not err.retriable:
                raise
            # Not the key's and not passing: every key would get it (point 40).
            raise TurnError(err.code, err.message, False, err.upstream_body, err.status,
                            err.retry_after_s) from err
        for out in log.settle():
            yield out

    return attempt


# ---------------------------------------------------------------------------
# The words the person reads
# ---------------------------------------------------------------------------

def _in_words(seconds: float) -> str:
    seconds = max(1, int(math.ceil(seconds)))
    if seconds < 90:
        return "%d second%s" % (seconds, "" if seconds == 1 else "s")
    minutes = int(math.ceil(seconds / 60.0))
    return "%d minutes" % minutes


def _waiting(pool: ResolvedPool, wait: float) -> KeyWaiting:
    if len(pool.members) > 1:
        head = "Every key in %s is resting. The reply goes on when the first one is back" % pool.name
    else:
        head = "The only key in %s is resting. The reply goes on when it is back" % pool.name
    return KeyWaiting(pool.id, pool.name, round(max(0.0, wait), 1),
                      "%s, in about %s." % (head, _in_words(wait)))


def _rotated(pool: ResolvedPool, old: PoolMember, new: PoolMember, kind: str) -> KeyRotated:
    words = _LIMIT_WORDS.get(kind, "could not be used")
    return KeyRotated(pool.id, pool.name, old.name, new.name, kind,
                      "%s %s, so this reply goes on with %s." % (old.name, words, new.name))


def _stopped_words(pool: ResolvedPool, first_back_at: Optional[float]) -> str:
    label = " ".join(str(pool.name or "").split()) or "this key pool"
    when = local_hhmm(first_back_at) if first_back_at else ""
    if len(pool.members) > 1:
        head = "You stopped this reply while every key in %s was resting." % label
        tail = " The first one is back at %s." % when if when else ""
    else:
        head = "You stopped this reply while the only key in %s was resting." % label
        tail = " It is back at %s." % when if when else ""
    return head + tail


def _paused(pool: ResolvedPool, paused: Paused) -> PoolPaused:
    names = {m.id: m.name for m in pool.members}
    reasons = tuple({"id": r.member_id, "key": names.get(r.member_id, ""), "kind": r.kind,
                     "back_at": r.back_at}
                    for r in paused.reasons)
    return PoolPaused(pool.id, pool.name, paused_message(pool.name, paused), reasons,
                      paused.first_back_at)


# ---------------------------------------------------------------------------
# The send
# ---------------------------------------------------------------------------

async def stream_pooled(
    fn: Callable[..., AsyncGenerator[StreamEvent, None]],
    context: Any,
    handle: KeyPoolHandle,
    *,
    retry: Callable[..., AsyncGenerator[StreamEvent, None]],
    sleep: Optional[Callable[[float], Any]] = None,
) -> AsyncGenerator[StreamEvent, None]:
    """Stream ``fn`` (a provider bridge) through ``handle``'s pool. ``retry``
    is ``api_client._retry_on_transient``, today's same-key retry."""
    sleep = sleep or _sleep
    model = context.model_config.model_id
    session = context.session_id or ""
    # keypool-c1d: a Continue starts from the saved reply's text, on the
    # key the person chose (both consumed by the turn's first model call).
    seed, handle._seed = handle._seed, ""
    prefer, handle._prefer = handle._prefer, None
    reply = {"kept": seed}                               # text this model call kept, every key
    attempt = _per_key(fn, handle, reply)
    carried: Optional[StreamContinued] = (               # the next send carries the reply on
        StreamContinued(attempt=0, kept_chars=len(seed), dropped_thinking=False,
                        message=RESUMED_WORDS) if seed else None)
    notices: set = set()
    rested: dict = {}                                    # member id -> not before (this reply)
    sends = 0
    # keypool-c1c item 4: the key the turn's last model call was cut on after
    # a finished tool call -- a different key now is told with KeyRotated.
    last, last_kind = handle._cut or (None, "")
    handle._cut = None
    looped = False
    while True:
        if session and stop_broker.is_stopped(session):
            # On purpose, handle.waiting stays set, and turn_handler sends one
            # more event after this; the stopped-during-the-wait card needs both.
            return                                       # Stop while the keys rest
        handle.waiting = None                            # not waiting until told so
        if looped:                                       # the handle was resolved just now
            gone = handle.refresh()
            if gone:
                yield TurnError(code="key_pool_unusable", message=gone, retriable=False)
                return
        looped = True
        pool = handle.pool
        if prefer is not None and handle.member(prefer) is not None:
            choice = Ready(prefer, handle.state.now())   # the person's choice, once
        else:
            choice = handle.state.pick(pool.id, handle.member_ids(), model)
        prefer = None
        if isinstance(choice, Paused):
            yield _paused(pool, choice)
            return
        member = None if isinstance(choice, Waiting) else handle.member(choice.member_id)
        now = handle.state.now()
        if member is not None and member.id in rested:
            # A clock set back restarts the rest from now: at most one rest
            # period, never the jump (the state's own _rebase rule).
            rested[member.id] = min(rested[member.id], now + LAP_FLOOR_S[0])
        if member is not None and rested.get(member.id, 0.0) > now:
            # Fail closed: a key this reply saw fail is never sent to again
            # inside its first lap's rest, whatever the state file says.
            member, choice = None, Waiting(rested[member.id])
        if member is None:
            wait = choice.next_try_s(now) if isinstance(choice, Waiting) else WAIT_TICK_S
            handle.waiting, handle._wait_rests = _waiting(pool, wait), dict(rested)
            yield handle.waiting
            # stopall-a: Stop ends the rest at once (the loop top then returns).
            await turn_cancel.sleep(min(WAIT_TICK_S, max(wait, 0.05)), session, sleep)
            continue
        if last is not None and member.id != last.id:
            yield _rotated(pool, last, member, last_kind)
        if sends:
            yield (dataclasses.replace(carried, attempt=sends + 1) if carried
                   else StreamRestarted(attempt=sends + 1))
        elif seed:
            # keypool-c1d: the saved text is this call's first block (the tool
            # loop's history keeps it), and the page hears the reply goes on.
            yield ContentBlockCaptured(index=0, block={"type": "text", "text": seed})
            yield dataclasses.replace(carried, attempt=1)
        sends += 1
        handle.use(member)
        failed = False
        ctx = context if not reply["kept"] else dataclasses.replace(
            context, messages=continued_messages(context.messages, reply["kept"]))
        try:
            async with contextlib.aclosing(retry(attempt, handle.bind(ctx))) as events:
                async for event in events:
                    if isinstance(event, TurnError):
                        failed = True
                    if isinstance(event, ModelNotice):
                        if event.text in notices:
                            continue                     # shown once, whatever the key
                        notices.add(event.text)
                    yield event
        except _KeyLimit as limit:
            handle.state.record_failure(pool.id, member.id, limit.verdict.kind,
                                        limit.verdict.retry_after_s, started_at=choice.started_at,
                                        model=model)
            if limit.log.kept_kind == KEPT_TOOL:
                # fold 6: ends as tool_use; the tools run, the pool picks next
                # (and the next call tells a key change, keypool-c1c item 4).
                handle._cut = (member, limit.verdict.kind)
                return
            reply["kept"] += "".join(limit.log.text)
            if reply["kept"]:                            # fold 4: kept by any key so far
                dropped = limit.log.thinking_after_kept
                carried = StreamContinued(attempt=0, kept_chars=len(reply["kept"]),
                                          dropped_thinking=dropped, message=CONTINUED_WORDS[dropped])
            last, last_kind = member, limit.verdict.kind
            rested[member.id] = handle.state.now() + LAP_FLOOR_S[0]
            continue
        # A send ended by Stop (the first-word watch ends it cleanly) is not
        # the key's success: nothing was answered (fix round 1, ruling 3).
        if not failed and not (session and stop_broker.is_stopped(session)):
            handle.state.record_success(pool.id, member.id, model)
        return


__all__ = ["KeyPoolHandle", "WAIT_TICK_S", "stream_pooled"]
