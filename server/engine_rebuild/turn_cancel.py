"""turn_cancel.py -- Stop cancels the TURN, wherever the turn is waiting (stopall-a).

Plan: docs/PLANS/ide-chat-experience/2026-10-29-stopall-a-stop-ends-all-server-work.md
Guide: docs/Master-Project-Guide/rebuild/backend/turn-cancel.md

Why: the Stop signal used to be ONE flag per chat, cleared whenever any reply
in the chat started or ended, and read only between events. A late Stop could
end the next reply; two replies in one chat cleared each other's Stop; a reply
waiting on a question, a retry pause or a quiet provider heard Stop late or
never.

What: every running reply (a turn) registers a token for its chat when its
pump starts (``begin``) and removes it when the pump ends (``end``). Stop
cancels every live turn of the chat (``cancel_chat``) -- or one turn
(``cancel_turn``). A token belongs to one turn: a new send starts with a fresh
one, so an old Stop can never end it, and one turn ending never clears
another's Stop.

Every place a turn waits reads its token: the pump's event pull
(``next_or_stop``), a key pool rest and a retry pause (``sleep``), the
first-word watch, an open question (``stop_waiter``). A cancel wakes every
async waiter at once on its own event loop (``loop.call_soon_threadsafe``),
so no wait polls. A tool that is already running is waited for and its result
kept (``tool_guard``; ending the running command itself is job stopall-d);
no tool starts on a cancelled turn and the model is not called again.

The token of the turn the code runs in rides a context variable, set at
``begin`` in the pump's thread and copied into every task of that turn; code
outside a turn finds the chat's newest live turn by chat id. All state is in
memory: after a restart nothing is running and a Stop says so.
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import inspect
import threading
import uuid
from typing import Any, Awaitable, Callable, Iterator, Optional

#: ``next_or_stop`` results: the turn was cut by Stop / the turn's events ended.
STOPPED = object()
END = object()

#: After Stop, how long the pump lets the turn's wait points end on their own
#: (each hears the token within one loop tick) before it cuts the pull. A
#: running tool is always waited for; its result is kept.
UNWIND_GRACE_S: float = 0.5

#: The result a tool call gets when the turn was stopped before it ran.
NOT_RUN = ("The person stopped this reply before this tool call ran, so it did "
           "not run. No changes were made.")
#: The result an open question gets when the turn was stopped.
QUESTION_STOPPED = ("The person stopped this reply before answering the question. "
                    "Do not assume an answer.")
#: The reason a question cancelled by Stop carries (``question_broker``).
STOP_REASON = "stopped"

_lock = threading.Lock()
_live: dict[str, list["TurnToken"]] = {}       # chat id -> live turns, oldest first
_by_id: dict[str, "TurnToken"] = {}            # turn id -> live turn
#: A Stop that found no live turn: chat id -> (the action id the chat's hold
#: carried then, or "" -- the stop_broker shim's flag; the chat file).
_pending: dict[str, tuple[str, str]] = {}
#: stopall-e-fix2: sends the person stopped before any turn answered them --
#: action id -> chat file. Each one's turn starts cancelled whenever it
#: registers (the next send's turn never spends it), and /api/send refuses it.
_stopped_sends: dict[str, str] = {}
_current: contextvars.ContextVar[Optional["TurnToken"]] = contextvars.ContextVar(
    "turn_cancel_current", default=None)
_collector: contextvars.ContextVar[Optional[list]] = contextvars.ContextVar(
    "turn_cancel_collector", default=None)
#: The turn whose tool call the code runs inside (``tool_guard``), else None.
_guarded: contextvars.ContextVar[Optional["TurnToken"]] = contextvars.ContextVar(
    "turn_cancel_guarded", default=None)


class TurnStopped(BaseException):
    """Raised by ``unless_stopped`` inside a guarded tool call when Stop ended
    the wait before the tool started; ``tool_guard`` answers it "not run". A
    BaseException, so no ``except Exception`` on the way can swallow it and go
    on to run the tool."""


def _file_key(chat_file: str) -> str:
    """The chat file as the chat's hold names it (``normalize_chat_id``); ""
    for none."""
    if not chat_file:
        return ""
    from server.chatsync import normalize_chat_id
    return normalize_chat_id(chat_file)


class TurnToken:
    """One running turn's cancel state. Thread-safe: Stop arrives on the
    ``/stop`` request thread, the turn runs on the pump's event loop.
    ``action_id`` is the send the turn answers (the chat hold's id; "" for a
    stream that owns no hold): a Stop can name it."""

    def __init__(self, chat_id: str, chat_file: str = "", action_id: str = "") -> None:
        self.turn_id = "turn_%s" % uuid.uuid4().hex[:12]
        self.chat_id = chat_id
        self.chat_file = _file_key(chat_file)
        self.action_id = str(action_id or "")
        self.ended = False
        self._flag = threading.Event()
        self._waiters: list[asyncio.Future] = []
        self._tools = 0
        self._reset: Optional[contextvars.Token] = None

    @property
    def cancelled(self) -> bool:
        return self._flag.is_set()

    @property
    def tool_running(self) -> bool:
        return self._tools > 0

    def cancel(self) -> bool:
        """Cancel this turn; True only the first time."""
        with _lock:
            if self._flag.is_set():
                return False
            self._flag.set()
            waiters, self._waiters = self._waiters, []
        for fut in waiters:
            _wake(fut)
        return True

    def waiter(self) -> asyncio.Future:
        """A future on the running loop, done when the turn is cancelled
        (already done if it is). Cancel it when no longer needed."""
        fut = asyncio.get_running_loop().create_future()
        with _lock:
            if not self._flag.is_set():
                self._waiters.append(fut)
                fut.add_done_callback(self._forget)
                return fut
        fut.set_result(True)
        return fut

    def _forget(self, fut: asyncio.Future) -> None:
        with _lock:
            with contextlib.suppress(ValueError):
                self._waiters.remove(fut)

    @contextlib.contextmanager
    def running_tool(self) -> Iterator[None]:
        with _lock:
            self._tools += 1
        try:
            yield
        finally:
            with _lock:
                self._tools -= 1


def _wake(fut: asyncio.Future) -> None:
    loop = fut.get_loop()
    if loop.is_closed():
        return
    with contextlib.suppress(RuntimeError):      # the loop closed meanwhile
        loop.call_soon_threadsafe(_set_done, fut)


def _set_done(fut: asyncio.Future) -> None:
    if not fut.done():
        fut.set_result(True)


# ---------------------------------------------------------------------------
# The registry
# ---------------------------------------------------------------------------

def begin(chat_id: str, chat_file: str = "", action_id: str = "") -> TurnToken:
    """Register a new turn of *chat_id* and make it the current one in this
    context. A Stop that found no turn before is matched by identity, never
    by clock: one kept for this turn's send (*action_id*, the chat's hold)
    starts the turn already cancelled; any other is dropped -- a new turn
    never inherits an old Stop."""
    token = TurnToken(chat_id or "", chat_file or "", action_id)
    with _lock:
        hit = _take_pending(token)
        _live.setdefault(token.chat_id, []).append(token)
        _by_id[token.turn_id] = token
    if hit:
        token._flag.set()                           # no waiter can exist yet
    token._reset = _current.set(token)
    bucket = _collector.get()
    if bucket is not None:
        bucket.append(token)
    return token


def end(token: TurnToken) -> None:
    """The turn is over: unregister it (idempotent). Its cancel state stays
    readable on the token."""
    with _lock:
        token.ended = True
        _by_id.pop(token.turn_id, None)
        turns = _live.get(token.chat_id)
        if turns is not None:
            with contextlib.suppress(ValueError):
                turns.remove(token)
            if not turns:
                _live.pop(token.chat_id, None)
    reset, token._reset = token._reset, None
    if reset is not None:
        with contextlib.suppress(ValueError, RuntimeError):   # another context
            _current.reset(reset)


def cancel_chat(chat_id: str) -> list[str]:
    """Cancel every live turn of *chat_id*. Returns the turn ids this call
    cancelled (a turn already cancelled, or none running: empty)."""
    with _lock:
        turns = list(_live.get(chat_id or "", ()))
    return [t.turn_id for t in turns if t.cancel()]


def _take_pending(token: TurnToken) -> bool:
    """(Under ``_lock``.) Drop the Stop kept for *token*'s chat; True when one
    was kept for *token*'s own send -- by the chat id, or by the chat file (an
    unminted chat's Stop resolves ``<chat>__default``, its turn
    ``<chat>__<agent>``). An empty send id matches nothing."""
    kept = _pending.pop(token.chat_id, None)
    hit = bool(token.action_id) and kept is not None and kept[0] == token.action_id
    stopped_in = _stopped_sends.get(token.action_id) if token.action_id else None
    if stopped_in is not None and (not stopped_in or not token.chat_file
                                   or stopped_in == token.chat_file):
        del _stopped_sends[token.action_id]
        hit = True
    if token.action_id and token.chat_file:
        for key, (action_id, chat_file) in list(_pending.items()):
            if action_id == token.action_id and chat_file == token.chat_file:
                del _pending[key]
                hit = True
    return hit


def _held_action(chat_file: str) -> str:
    """The action id of *chat_file*'s hold (``TurnGate``), or ""."""
    if not chat_file:
        return ""
    from server.chatsync import TurnGate
    held = TurnGate.get_instance().current(chat_file)
    return str((held or {}).get("action_id") or "")


def _matching(chat_id: str, chat_file: str, action_id: str) -> list[TurnToken]:
    """(Under ``_lock``.) The live turns a Stop reaches: *chat_id*'s and every
    turn of the same chat file (an unminted chat runs under
    ``<chat>__<agent>``); only the one answering *action_id* when given."""
    found = list(_live.get(chat_id, ()))
    if chat_file:
        found += [t for turns in _live.values() for t in turns
                  if t.chat_file == chat_file and t not in found]
    return [t for t in found if not action_id or t.action_id == action_id]


def stop(chat_id: str, chat: str = "", action_id: str = "") -> dict:
    """The person's Stop (the ``/stop`` route), bound to one turn's identity:
    the send *action_id* names (the chat hold's id), else every live turn of
    the chat (*chat_id*, and of the chat file *chat*). Each is cancelled, and
    the open approval and question of each reached session are ended now --
    the approval as cancel (the tool does not run), the question as stopped.

    When no turn answering the Stop is live yet (the send was accepted, its
    stream has not begun), the Stop is kept for the hold's send and that turn
    starts cancelled (``begin``); the answer then carries ``pending``. That
    hold ends now and every page hears ``turn_ended`` (stopped), so a new send
    is accepted at once (stopall-e-fix2); a named send with no turn and no
    hold yet is refused when its /api/send lands (``send_stopped``). A Stop
    that reached a live turn keeps nothing; a Stop that found nothing at all
    leaves the shim's flag (bounded). Answers
    ``{"stopped": true, "turns": [<the turn ids it cancelled>]}``."""
    from server.engine_rebuild import approval_broker, question_broker
    chat_id, chat_file, action_id = chat_id or "", _file_key(chat), action_id or ""
    held = _held_action(chat_file)
    with _lock:     # one step with begin(): a turn registers before or after, never between
        targets = _matching(chat_id, chat_file, action_id)
        # The hold's send, when no live turn answers it yet and the Stop is for it.
        keep = held if (held and held not in {t.action_id for t in targets}
                        and action_id in ("", held)) else ""
        # fix2 item 4: a Stop that reached a live turn keeps nothing; a held
        # send with no turn yet is kept for that send; a Stop that found
        # nothing at all leaves the shim's flag (plan check fold 1), bounded.
        if keep or not (action_id or targets):
            _keep_pending(chat_id, keep, chat_file)
        # stopall-e-fix2: the send this Stop is for, when no live turn answers
        # it -- the held one, or the one it names (its /api/send may land later).
        unanswered = keep or (action_id if not targets else "")
        if unanswered:
            _keep_stopped_send(unanswered, chat_file)
    answer: dict = {"stopped": True, "turns": [t.turn_id for t in targets if t.cancel()]}
    if keep:
        answer["pending"] = True
    if unanswered and chat_file:
        # Its hold (taken before this Stop, or in the gap since the read
        # above) ends now unless a stream already writes for it.
        from server.chatsync import end_stopped_hold
        end_stopped_hold(chat_file, unanswered)
    sessions = {t.chat_id for t in targets} | (set() if action_id else {chat_id})
    for session in sessions:
        approval_broker.cancel_approval(session)
        question_broker.cancel_question(session, reason=STOP_REASON)
    return answer


def stop_body_error(data: Any) -> Optional[dict]:
    """The 400 answer for a ``/stop`` body that cannot name a turn, or None:
    a body naming no chat (``session_id`` / ``chat``), or a field that is not
    text -- each answer names the field that is wrong."""
    if not isinstance(data, dict):
        data = {}
    chat_fields = [data.get("session_id"), data.get("chat")]
    if not any(chat_fields) or not all(v is None or isinstance(v, str) for v in chat_fields):
        return {"error": "stop_needs_chat", "message": "Stop needs the chat it is for."}
    if not (data.get("action_id") is None or isinstance(data.get("action_id"), str)):
        return {"error": "stop_bad_action_id",
                "message": "The action_id of a Stop names a send and must be text."}
    return None


def cancel_turn(turn_id: str) -> bool:
    """Cancel one live turn; False when it is unknown, over or already cancelled."""
    with _lock:
        token = _by_id.get(turn_id or "")
    return token.cancel() if token is not None else False


def live_turns(chat_id: str) -> list[str]:
    with _lock:
        return [t.turn_id for t in _live.get(chat_id or "", ())]


def current(chat_id: Optional[str] = None) -> Optional[TurnToken]:
    """The turn this code runs in when it is *chat_id*'s (or *chat_id* is
    None); otherwise the newest live turn of *chat_id*; else None."""
    token = _current.get()
    if token is not None and not token.ended and (chat_id is None or token.chat_id == chat_id):
        return token
    if not chat_id:
        return None
    with _lock:
        turns = _live.get(chat_id)
        return turns[-1] if turns else None


def stopped(chat_id: Optional[str]) -> bool:
    """True when the current turn of *chat_id* is cancelled."""
    token = current(chat_id) if chat_id else None
    return token is not None and token.cancelled


@contextlib.contextmanager
def collect() -> Iterator[list]:
    """Collect the turns begun in this context (``turn_scope`` reads whether
    its reply was stopped after the pump ended)."""
    bucket: list = []
    reset = _collector.set(bucket)
    try:
        yield bucket
    finally:
        _collector.reset(reset)


# -- the pending flag (stop_broker's shim, plan check fold 1) ------------------

#: At most this many kept Stops: a Stop for a chat that never runs again is
#: forgotten oldest first, never kept until a restart.
PENDING_LIMIT = 256


def _keep_pending(chat_id: str, action_id: str, chat_file: str) -> None:
    """(Under ``_lock``.) Keep a Stop for *chat_id*, newest last, bounded."""
    _pending.pop(chat_id, None)
    _pending[chat_id] = (action_id, chat_file)
    while len(_pending) > PENDING_LIMIT:
        del _pending[next(iter(_pending))]


def _keep_stopped_send(action_id: str, chat_file: str) -> None:
    """(Under ``_lock``.) Remember the stopped send *action_id*, bounded."""
    _stopped_sends.pop(action_id, None)
    _stopped_sends[action_id] = chat_file
    while len(_stopped_sends) > PENDING_LIMIT:
        del _stopped_sends[next(iter(_stopped_sends))]


def send_stopped(action_id, chat_file: str = "") -> bool:
    """True when the person stopped the send *action_id* (of *chat_file*)
    before any turn answered it: /api/send refuses it (stopall-e-fix2)."""
    if not action_id or not isinstance(action_id, str):
        return False
    key = _file_key(chat_file)
    with _lock:
        stopped_in = _stopped_sends.get(action_id)
    return stopped_in is not None and (not stopped_in or not key or stopped_in == key)


def mark_pending(chat_id: str, action_id: str = "", chat_file: str = "") -> None:
    """Keep a Stop that found no turn: for the send *action_id* (the chat
    hold's), or -- empty -- as the shim's flag, which no turn ever inherits."""
    with _lock:
        _keep_pending(chat_id or "", str(action_id or ""), _file_key(chat_file))


def clear_pending(chat_id: str) -> None:
    with _lock:
        _pending.pop(chat_id or "", None)


def drop_pending(action_id: str) -> None:
    """The send *action_id* is over (its hold released): nothing is kept for it."""
    if not action_id:
        return
    with _lock:
        for key in [k for k, (a, _f) in _pending.items() if a == action_id]:
            del _pending[key]
        _stopped_sends.pop(action_id, None)


def pending(chat_id: str) -> bool:
    with _lock:
        return (chat_id or "") in _pending


# ---------------------------------------------------------------------------
# Waiting on the token
# ---------------------------------------------------------------------------

def stop_waiter(chat_id: Optional[str]) -> Optional[asyncio.Future]:
    """A future done when *chat_id*'s current turn is cancelled, or None when
    no turn is running for it."""
    token = current(chat_id) if chat_id else None
    return token.waiter() if token is not None else None


async def _first(aws: set) -> None:
    await asyncio.wait(aws, return_when=asyncio.FIRST_COMPLETED)


async def sleep(seconds: float, chat_id: Optional[str],
                sleep_fn: Optional[Callable[[float], Any]] = None) -> bool:
    """Sleep *seconds* (through *sleep_fn*; ``asyncio.sleep`` looked up at
    call time, so a test's patch holds), ending at once on Stop. True when the
    turn is cancelled."""
    token = current(chat_id) if chat_id else None
    if token is not None and token.cancelled:
        return True
    nap = (sleep_fn or asyncio.sleep)(seconds)
    if token is None or not inspect.isawaitable(nap):
        if inspect.isawaitable(nap):
            await nap
        return stopped(chat_id)
    nap_task = asyncio.ensure_future(nap)
    stop = token.waiter()
    try:
        await _first({nap_task, stop})
    finally:
        for fut in (nap_task, stop):
            if not fut.done():
                fut.cancel()
    return token.cancelled


async def next_or_stop(agen: Any, token: Optional[TurnToken],
                       grace: Optional[float] = None) -> Any:
    """The pump's pull: the next event of *agen*, ``END`` when it is over, or
    ``STOPPED`` when Stop cut the pull. After Stop the pull is given *grace*
    seconds to end on its own (every wait point hears the token); a running
    tool is waited for (its result is kept); anything else is cancelled."""
    grace = UNWIND_GRACE_S if grace is None else grace
    pull = asyncio.ensure_future(agen.__anext__())
    stop = token.waiter() if token is not None else None
    cut = False
    try:
        await _first({pull, stop} if stop is not None else {pull})
        while not pull.done():
            await asyncio.wait({pull}, timeout=grace)
            if not pull.done() and not token.tool_running:
                cut = True
                pull.cancel()
                await asyncio.wait({pull})
    finally:
        if stop is not None and not stop.done():
            stop.cancel()
    if cut:
        if not pull.cancelled():
            pull.exception()                      # retrieved: never "never retrieved"
        return STOPPED
    try:
        return pull.result()
    except StopAsyncIteration:
        return END


def tool_guard(dispatcher_fn: Callable[..., Awaitable[Any]],
               token: TurnToken) -> Callable[..., Awaitable[Any]]:
    """*dispatcher_fn*, marked as a running tool while it runs (the pump waits
    for it after Stop and keeps its result), refusing to start on a cancelled
    turn (a not-run result, so the call stays answered)."""

    async def guarded(tu: Any, *args: Any, **kwargs: Any) -> Any:
        if token.cancelled:
            return not_run(tu)
        mark = _guarded.set(token)
        try:
            with token.running_tool():
                return await dispatcher_fn(tu, *args, **kwargs)
        except TurnStopped:                 # a wait before the tool heard Stop
            return not_run(tu)
        finally:
            _guarded.reset(mark)

    return guarded


async def unless_stopped(aw: Awaitable[Any]) -> Any:
    """Await *aw* -- a wait on a guarded tool call's path BEFORE the tool runs
    (the A3 consult) -- unless that call's turn is stopped first: then
    *aw*'s task is cancelled (a billed call ends its request) and
    ``TurnStopped`` is raised, so the tool does not start. Inside the tool
    guard only the tool's own execute may run past a Stop. Outside a guard
    (no turn, an unguarded caller) it is a plain await."""
    token = _guarded.get()
    if token is None:
        return await aw
    task = asyncio.ensure_future(aw)
    stop = token.waiter()
    try:
        await _first({task, stop})
    finally:
        if not stop.done():
            stop.cancel()
    if not token.cancelled:
        return task.result()
    if not task.done():
        task.cancel()
        await asyncio.wait({task})
    if not task.cancelled():
        task.exception()                    # retrieved: never "never retrieved"
    raise TurnStopped()


def not_run(tu: Any) -> tuple:
    """The (result, log entry) of a tool call refused on a stopped turn."""
    from server.engine_rebuild.stream_events import ToolResultBlock
    from server.engine_rebuild.tool_dispatcher import DispatchLogEntry
    block = ToolResultBlock(tool_use_id=tu.tool_use_id, content=NOT_RUN, is_error=True)
    log = DispatchLogEntry(tool_name=tu.name, duration_ms=0.0, is_error=True,
                           content_size=len(NOT_RUN), error_reason=STOP_REASON)
    return block, log


def kept_result(result_block: Any, log_entry: Any) -> Any:
    """What a tool call that returned on a stopped turn keeps: its own result
    -- except a call that was waiting for the person (an approval card not yet
    shown, a question not yet asked), which did not run or was not answered."""
    from server.engine_rebuild.question_broker import is_question
    from server.engine_rebuild.stream_events import ToolResultBlock
    if getattr(log_entry, "error_reason", None) == "permission_ask_user":
        return ToolResultBlock(tool_use_id=result_block.tool_use_id, content=NOT_RUN,
                               is_error=True)
    if is_question(result_block):
        return ToolResultBlock(tool_use_id=result_block.tool_use_id,
                               content=QUESTION_STOPPED, is_error=True)
    return result_block


__all__ = [
    "END", "NOT_RUN", "QUESTION_STOPPED", "STOPPED", "STOP_REASON", "TurnStopped", "TurnToken",
    "UNWIND_GRACE_S", "begin", "cancel_chat", "cancel_turn", "clear_pending", "collect",
    "current", "drop_pending", "end", "kept_result", "live_turns", "mark_pending",
    "next_or_stop", "not_run", "pending", "send_stopped", "sleep", "stop", "stop_body_error",
    "stop_waiter", "stopped",
    "tool_guard", "unless_stopped",
]
