"""task_manager.py -- background task registry + lifecycle for the Rebuild engine.

SB-2.4 scope (per-session TaskRegistry):
    - TaskRegistry class encapsulates the lock, task dict, and runner slot.
      Each session may hold its own registry instance; tasks do not leak
      across sessions.
    - Module-level ``_default_registry`` preserves the legacy API surface:
      the existing module functions (``spawn``, ``get``, ``register_runner``,
      etc.) are thin shims that delegate to ``_default_registry`` so the
      six task tools and any other caller continue to work unchanged.
    - Bounded output buffers: ``output_parts`` is capped at
      ``MAX_OUTPUT_PARTS`` (ring-buffer semantics) and ``pending_messages``
      is capped at ``MAX_PENDING_MESSAGES`` (hard reject with TaskError).

The runner contract (``TaskRunner`` callable signature) is stable across
slices and is the integration seam with the live route dispatcher.
"""
from __future__ import annotations

import dataclasses
import enum
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Callable, Optional

__all__ = [
    "TaskStatus",
    "TaskHandle",
    "TaskError",
    "TaskRunner",
    "TaskType",
    "DreamTurn",
    "TaskRegistry",
    "MAX_OUTPUT_PARTS",
    "MAX_PENDING_MESSAGES",
    "get_session_registry",
    "spawn",
    "get",
    "list_all",
    "cancel",
    "send_message",
    "register_runner",
    "clear_runner",
    "register_dream_task",
    "add_dream_turn",
    "complete_dream_task",
    "fail_dream_task",
]


# ---------------------------------------------------------------------------
# Buffer limits (SB-2.4 Slice C: DEFECT-F bounded buffers)
# ---------------------------------------------------------------------------

# Maximum number of output fragments retained per task. When this ceiling is
# reached, the oldest fragments are discarded so recent output remains
# observable while long-running tasks cannot exhaust process memory.
MAX_OUTPUT_PARTS: int = 10_000

# Maximum number of pending messages queued on a task. Once reached, any
# further ``send_message`` call raises ``TaskError``. This backpressure
# surface forces callers to drain or cancel rather than silently accumulating.
MAX_PENDING_MESSAGES: int = 500


class TaskError(RuntimeError):
    pass


class TaskStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    ERROR = "error"
    CANCELLED = "cancelled"


class TaskType(str, enum.Enum):
    STANDARD = "standard"
    DREAM = "dream"


@dataclasses.dataclass(frozen=True)
class DreamTurn:
    content: str
    timestamp: datetime


TaskRunner = Callable[
    [str, Optional[str], Optional[str], Callable[[str], None], Callable[[], bool]],
    None,
]


@dataclasses.dataclass(frozen=True)
class TaskHandle:
    task_id: str
    prompt: str
    model: Optional[str]
    agent_id: Optional[str]
    status: TaskStatus
    output: str
    error: Optional[str]
    created_at: datetime
    completed_at: Optional[datetime]
    task_type: TaskType = TaskType.STANDARD
    messages: tuple[str, ...] = ()
    turns: tuple[DreamTurn, ...] = ()


@dataclasses.dataclass
class _TaskRecord:
    task_id: str
    prompt: str
    model: Optional[str]
    agent_id: Optional[str]
    status: TaskStatus
    task_type: TaskType
    output_parts: list
    pending_messages: list
    turn_log: list
    error: Optional[str]
    created_at: datetime
    completed_at: Optional[datetime]
    cancel_requested: bool
    thread: Optional[threading.Thread]


# ---------------------------------------------------------------------------
# TaskRegistry -- per-session task registry encapsulating lock + tasks + runner
# ---------------------------------------------------------------------------


class TaskRegistry:
    """Per-session registry for background tasks.

    Encapsulates the lock, the task dict, and the runner slot so distinct
    sessions can manage independent task sets without cross-session bleed.

    Instances are safe for concurrent use from multiple threads. All
    registry mutations acquire the internal lock; the daemon thread and
    API-route callers may invoke methods concurrently.
    """

    __slots__ = ("_lock", "_tasks", "_runner")

    def __init__(self) -> None:
        self._lock: threading.Lock = threading.Lock()
        self._tasks: dict[str, _TaskRecord] = {}
        self._runner: Optional[TaskRunner] = None

    # -- runner slot ----------------------------------------------------

    def register_runner(self, runner: TaskRunner) -> None:
        if not callable(runner):
            raise TaskError("runner must be callable")
        with self._lock:
            self._runner = runner

    def clear_runner(self) -> None:
        with self._lock:
            self._runner = None

    # -- internal helpers ----------------------------------------------

    def _snapshot(self, record: _TaskRecord) -> TaskHandle:
        return TaskHandle(
            task_id=record.task_id,
            prompt=record.prompt,
            model=record.model,
            agent_id=record.agent_id,
            status=record.status,
            output="".join(record.output_parts),
            error=record.error,
            created_at=record.created_at,
            completed_at=record.completed_at,
            task_type=record.task_type,
            messages=tuple(record.pending_messages),
            turns=tuple(record.turn_log),
        )

    def _registry_read(self, task_id: str, field: str):
        with self._lock:
            rec = self._tasks.get(task_id)
            if rec is None:
                return None
            return getattr(rec, field)

    def _run_task(self, task_id: str, runner: TaskRunner) -> None:
        with self._lock:
            record = self._tasks.get(task_id)
            if record is None:
                return
            record.status = TaskStatus.RUNNING

        def append_output(text: str) -> None:
            if not isinstance(text, str):
                return
            with self._lock:
                rec = self._tasks.get(task_id)
                if rec is None:
                    return
                # Ring-buffer semantics: bound total fragment count to
                # prevent unbounded memory growth for long-running tasks.
                rec.output_parts.append(text)
                overflow = len(rec.output_parts) - MAX_OUTPUT_PARTS
                if overflow > 0:
                    del rec.output_parts[:overflow]

        def should_cancel() -> bool:
            with self._lock:
                rec = self._tasks.get(task_id)
                return rec is not None and rec.cancel_requested

        final_status = TaskStatus.DONE
        final_error: Optional[str] = None
        try:
            runner(
                self._registry_read(task_id, "prompt") or "",
                self._registry_read(task_id, "model"),
                self._registry_read(task_id, "agent_id"),
                append_output,
                should_cancel,
            )
        except BaseException as exc:
            # Broad catch: runner failures must never kill the thread silently.
            final_status = TaskStatus.ERROR
            final_error = str(exc) or exc.__class__.__name__

        with self._lock:
            rec = self._tasks.get(task_id)
            if rec is None:
                return
            if rec.cancel_requested:
                rec.status = TaskStatus.CANCELLED
            else:
                rec.status = final_status
            rec.error = final_error
            rec.completed_at = datetime.now(timezone.utc)

    # -- standard task lifecycle ----------------------------------------

    def spawn(
        self,
        prompt: str,
        *,
        model: Optional[str] = None,
        agent_id: Optional[str] = None,
    ) -> TaskHandle:
        if not isinstance(prompt, str) or not prompt.strip():
            raise TaskError("prompt must be a non-empty string")
        if self._runner is None:
            raise TaskError("no task runner registered; call register_runner() first")

        task_id = uuid.uuid4().hex
        now = datetime.now(timezone.utc)
        record = _TaskRecord(
            task_id=task_id,
            prompt=prompt,
            model=model,
            agent_id=agent_id,
            status=TaskStatus.PENDING,
            task_type=TaskType.STANDARD,
            output_parts=[],
            pending_messages=[],
            turn_log=[],
            error=None,
            created_at=now,
            completed_at=None,
            cancel_requested=False,
            thread=None,
        )
        with self._lock:
            self._tasks[task_id] = record

        thread = threading.Thread(
            target=self._run_task,
            args=(task_id, self._runner),
            name=f"hyperrelay-task-{task_id[:8]}",
            daemon=True,
        )
        with self._lock:
            record.thread = thread
        thread.start()

        with self._lock:
            return self._snapshot(record)

    def get(self, task_id: str) -> Optional[TaskHandle]:
        with self._lock:
            rec = self._tasks.get(task_id)
            if rec is None:
                return None
            return self._snapshot(rec)

    def list_all(self) -> list[TaskHandle]:
        with self._lock:
            return [self._snapshot(rec) for rec in self._tasks.values()]

    def cancel(self, task_id: str) -> bool:
        with self._lock:
            rec = self._tasks.get(task_id)
            if rec is None:
                return False
            if rec.task_type is TaskType.DREAM:
                raise TaskError(
                    "cancel() does not apply to dream tasks; use the dream lifecycle "
                    "API (fail_dream_task) to terminate a dream task"
                )
            if rec.status in (TaskStatus.DONE, TaskStatus.ERROR, TaskStatus.CANCELLED):
                return False
            rec.cancel_requested = True
            return True

    def send_message(self, task_id: str, message: str) -> bool:
        if not isinstance(message, str) or not message.strip():
            raise TaskError("message must be a non-empty string")
        with self._lock:
            rec = self._tasks.get(task_id)
            if rec is None:
                return False
            if rec.task_type is TaskType.DREAM:
                raise TaskError(
                    "send_message() does not apply to dream tasks; dream tasks are "
                    "driven turn-by-turn via the dream lifecycle API (add_dream_turn)"
                )
            if rec.status in (TaskStatus.DONE, TaskStatus.ERROR, TaskStatus.CANCELLED):
                return False
            if len(rec.pending_messages) >= MAX_PENDING_MESSAGES:
                raise TaskError(
                    "message queue is full; consume or cancel the task first"
                )
            rec.pending_messages.append(message)
            return True

    # -- dream-task lifecycle -------------------------------------------

    def register_dream_task(
        self,
        prompt: str,
        *,
        model: Optional[str] = None,
        agent_id: Optional[str] = None,
    ) -> TaskHandle:
        """Create a dream task in RUNNING state. No runner thread is spawned.

        Dream tasks are driven externally (turn-by-turn) by the autoDream
        subsystem.  The caller advances the task via add_dream_turn() and
        terminates it with complete_dream_task() or fail_dream_task().
        """
        if not isinstance(prompt, str) or not prompt.strip():
            raise TaskError("prompt must be a non-empty string")
        task_id = uuid.uuid4().hex
        now = datetime.now(timezone.utc)
        record = _TaskRecord(
            task_id=task_id,
            prompt=prompt,
            model=model,
            agent_id=agent_id,
            status=TaskStatus.RUNNING,
            task_type=TaskType.DREAM,
            output_parts=[],
            pending_messages=[],
            turn_log=[],
            error=None,
            created_at=now,
            completed_at=None,
            cancel_requested=False,
            thread=None,
        )
        with self._lock:
            self._tasks[task_id] = record
            return self._snapshot(record)

    def add_dream_turn(self, task_id: str, content: str) -> bool:
        if not isinstance(content, str) or not content.strip():
            raise TaskError("turn content must be a non-empty string")
        with self._lock:
            rec = self._tasks.get(task_id)
            if rec is None:
                return False
            if rec.task_type != TaskType.DREAM:
                return False
            if rec.status != TaskStatus.RUNNING:
                return False
            rec.turn_log.append(
                DreamTurn(content=content, timestamp=datetime.now(timezone.utc))
            )
            return True

    def complete_dream_task(self, task_id: str) -> bool:
        with self._lock:
            rec = self._tasks.get(task_id)
            if rec is None:
                return False
            if rec.task_type != TaskType.DREAM:
                return False
            if rec.status != TaskStatus.RUNNING:
                return False
            rec.status = TaskStatus.DONE
            rec.completed_at = datetime.now(timezone.utc)
            return True

    def fail_dream_task(self, task_id: str, error: str) -> bool:
        if not isinstance(error, str) or not error.strip():
            raise TaskError("error description must be a non-empty string")
        with self._lock:
            rec = self._tasks.get(task_id)
            if rec is None:
                return False
            if rec.task_type != TaskType.DREAM:
                return False
            if rec.status != TaskStatus.RUNNING:
                return False
            rec.status = TaskStatus.ERROR
            rec.error = error
            rec.completed_at = datetime.now(timezone.utc)
            return True

    # -- test-only reset ------------------------------------------------

    def _reset_for_tests(self) -> None:
        """Clear registry and runner. Joins any live task threads with short timeout.

        Instance-scoped reset: only clears this registry, not any peer
        registries. The default registry's module-level shims call this
        on the default instance only.
        """
        threads: list[threading.Thread] = []
        with self._lock:
            for rec in self._tasks.values():
                rec.cancel_requested = True
                if rec.thread is not None:
                    threads.append(rec.thread)
        deadline = time.time() + 1.0
        for t in threads:
            remaining = max(0.0, deadline - time.time())
            t.join(timeout=remaining)
        with self._lock:
            self._tasks.clear()
            self._runner = None


# ---------------------------------------------------------------------------
# Per-session registry resolver (SB-3.52: DEFECT-SB24-TASKBLEED)
# ---------------------------------------------------------------------------
#
# Each distinct session_id maps to its own TaskRegistry instance.  Tools and
# route handlers that carry a session_id must resolve their registry through
# ``get_session_registry(session_id)`` rather than going through the module-
# level shim functions.  The shim functions continue to delegate to
# ``_default_registry`` for backward compatibility with callers that predate
# this routing layer.
#
# Concurrency model: ``_REGISTRIES_LOCK`` serialises lookup + creation so
# that two concurrent requests for the same fresh session_id produce exactly
# one registry instance.  After the instance is stored, reads hit an
# already-populated dict entry and do not need the lock.  The lock is a
# module-level threading.Lock (not RLock) -- no code path inside this module
# acquires it while already holding it.

_REGISTRIES: dict[str, TaskRegistry] = {}
_REGISTRIES_LOCK: threading.Lock = threading.Lock()


def get_session_registry(session_id: str) -> TaskRegistry:
    """Return the TaskRegistry bound to *session_id*, creating it on first access.

    Callers with a session context (tool execute() methods, SSE route handlers)
    must use this function instead of the module-level shim functions so that
    each session operates on an isolated task pool.

    Args:
        session_id: Non-empty string that uniquely identifies the caller's
                    session.  Typically ``ctx.session_id`` from ToolContext
                    or the session identifier resolved by the route handler.

    Returns:
        The TaskRegistry instance for *session_id*.  Repeated calls with the
        same *session_id* return the same instance.
    """
    if not session_id:
        raise ValueError("session_id must be a non-empty string")
    with _REGISTRIES_LOCK:
        reg = _REGISTRIES.get(session_id)
        if reg is None:
            reg = TaskRegistry()
            _REGISTRIES[session_id] = reg
        return reg


def _reset_session_registries_for_tests() -> None:
    """Clear all per-session registries.  Test-only; not part of the public API.

    Calls ``_reset_for_tests`` on every live session registry so that any
    running task threads are cancelled and joined before the dict is cleared.
    This prevents thread leaks across test cases that each create session
    registries via ``get_session_registry``.
    """
    with _REGISTRIES_LOCK:
        registries = list(_REGISTRIES.values())
        _REGISTRIES.clear()
    for reg in registries:
        reg._reset_for_tests()


# ---------------------------------------------------------------------------
# Default registry + module-level shim API (backward compatibility)
# ---------------------------------------------------------------------------
#
# All existing callers (the six task tools, the dream subsystem, and tests)
# continue to use the module-level functions below. The shims delegate to
# ``_default_registry`` so the public API surface is unchanged while the
# underlying implementation is per-instance.
#
# New callers that carry a session_id should use get_session_registry() above.

_default_registry: TaskRegistry = TaskRegistry()


def register_runner(runner: TaskRunner) -> None:
    _default_registry.register_runner(runner)


def clear_runner() -> None:
    _default_registry.clear_runner()


def spawn(
    prompt: str,
    *,
    model: Optional[str] = None,
    agent_id: Optional[str] = None,
) -> TaskHandle:
    return _default_registry.spawn(prompt, model=model, agent_id=agent_id)


def get(task_id: str) -> Optional[TaskHandle]:
    return _default_registry.get(task_id)


def list_all() -> list[TaskHandle]:
    return _default_registry.list_all()


def cancel(task_id: str) -> bool:
    return _default_registry.cancel(task_id)


def send_message(task_id: str, message: str) -> bool:
    return _default_registry.send_message(task_id, message)


def register_dream_task(
    prompt: str,
    *,
    model: Optional[str] = None,
    agent_id: Optional[str] = None,
) -> TaskHandle:
    return _default_registry.register_dream_task(
        prompt, model=model, agent_id=agent_id
    )


def add_dream_turn(task_id: str, content: str) -> bool:
    return _default_registry.add_dream_turn(task_id, content)


def complete_dream_task(task_id: str) -> bool:
    return _default_registry.complete_dream_task(task_id)


def fail_dream_task(task_id: str, error: str) -> bool:
    return _default_registry.fail_dream_task(task_id, error)


def _reset_for_tests() -> None:
    _default_registry._reset_for_tests()


# Legacy module-level attribute access (PEP 562). The prior implementation
# exposed ``_lock``, ``_registry``, and ``_runner`` as module-level globals;
# at least one test (test_sprint3i_dream_task.py) reads ``tm._runner`` to
# assert it is None. Resolve those reads dynamically against the default
# registry so existing tests and tools keep working without modification.
# Diagnostic/test access only -- reads are not lock-protected.
def __getattr__(name: str):
    if name == "_runner":
        return _default_registry._runner
    if name == "_registry":
        return _default_registry._tasks
    if name == "_lock":
        return _default_registry._lock
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
