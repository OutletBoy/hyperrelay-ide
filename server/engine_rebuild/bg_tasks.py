"""bg_tasks.py -- the AI's background runs: start, read, stop, and survive a restart.

toolsfirst S3 (bgrun). Plan: docs/PLANS/ide-product/2026-12-02-toolsfirst-the-ides-tools-work-like-claude-codes.md
("S3 bgrun", its Inputs table). Guide: docs/Master-Project-Guide/rebuild/backend/bg-tasks.md.

``bash`` / ``powershell`` with ``run_in_background`` start the command here and
return a task id at once. The command is started, read and ended by
``tools/stoppable.py`` (``start_command`` / ``wait_command`` / its tree kill --
one copy of that code); its output goes to a bounded file (``bg_spool``).

The registry (``<relay>/bg_tasks/registry.json``, one relay folder for every
project) keeps every task of every chat: its chat_uuid AND chats folder (the
key: ``chat_ref.ChatRef``; two projects may each have a "main.json", and a
rename keeps the uuid), its last known chat file name (looked up again from
the uuid for an end note or an event), the command, the pid AND the process
start time, the state, exit code, who stopped it and the times. It is
rewritten whole (temp file, atomic replace) under one lock on every change.

Lifetime: a task belongs to its chat. It ends on ``task_stop`` (the AI), the
person's Stop (``server/routes/work.py``), the chat's deletion, and the
server's Ctrl-C shutdown. A server that died without a shutdown leaves tasks
marked running: the next start reports each one lost, with its last output,
and ends an orphan ONLY when the process under its pid started at the stored
start time (``stoppable.end_tree_by_pid``) -- a pid reused by another program
is never touched.

The AI is told when a run ends: one note per task through
``model_notes.add_note`` (S1's channel), with its output's look-alike labels
escaped (``model_notes.escape_labels``). A background run records no shell undo
(the plan's 12:2x ruling): its window would overlap every other command's.
"""
from __future__ import annotations

import dataclasses
import json
import logging
import os
import re
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from server.engine_rebuild import bg_spool, chat_ref
from server.engine_rebuild.bg_words import ReadOut, note_words
from server.engine_rebuild.chat_ref import ChatRef
from server.engine_rebuild.tools import stoppable

_log = logging.getLogger(__name__)

__all__ = [
    "BgRefused", "BgTasks", "FOLDER", "MAX_RUNNING_PER_CHAT", "MAX_RUNNING_PER_SERVER",
    "MAX_WAIT_SEC", "READ_MAX_BYTES", "ReadOut", "chat_of_session", "delete_chat_tasks",
    "instance", "recover_at_start", "shutdown_all",
]

FOLDER = "bg_tasks"
#: The most background tasks one chat, and the whole server, may run at once.
MAX_RUNNING_PER_CHAT: int = 5
MAX_RUNNING_PER_SERVER: int = 16
#: The longest one task_output call may wait (``wait_sec`` above it is capped and said).
MAX_WAIT_SEC: float = 120
#: The most output one read returns; the result says where the next read starts.
READ_MAX_BYTES: int = 30_000
#: The end note's last lines, within the note cap (model_notes.MAX_NOTE_CHARS).
NOTE_TAIL_LINES: int = 20
NOTE_TAIL_CHARS: int = 2_000
#: An ended task (record and spool) is kept this long after its end.
ENDED_KEEP_S: float = 24 * 3600
_STOP_WAIT_S = 2 * stoppable.KILL_WAIT_S + stoppable.DRAIN_S + 2
#: An ``until`` scan moves its read window forward by a window less this, so a
#: line cut by one window's end is whole in the next.
_UNTIL_OVERLAP = 4096

_PERSISTED = ("id", "chat", "chat_uuid", "chats_dir", "command", "description", "shell", "cwd",
              "pid", "proc_started", "state", "exit_code", "stopped_by", "created", "ended",
              "tool_use_id", "noted", "lost_from", "notes", "orphan_ended")


class BgRefused(Exception):
    """A start that was refused; ``str()`` is the plain sentence for the AI."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def _parse(value: Any) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


class _Stopper:
    """The ``cancel`` a background run's ``wait_command`` watches."""

    cancelled = False


@dataclasses.dataclass
class _Task:
    id: str
    chat: str
    chats_dir: str
    command: str
    chat_uuid: Optional[str] = None
    description: str = ""
    shell: str = "bash"
    cwd: str = ""
    pid: Optional[int] = None
    proc_started: Optional[int] = None
    state: str = "running"                 # running | exited | stopped | lost
    exit_code: Optional[int] = None
    stopped_by: Optional[str] = None       # ai | person | server shutdown | chat deleted
    created: str = ""
    ended: Optional[str] = None
    tool_use_id: str = ""
    noted: bool = False
    lost_from: Optional[int] = None
    notes: list = dataclasses.field(default_factory=list)
    orphan_ended: bool = False
    # this process only, never saved
    spool: Any = None
    running: Any = None
    stopper: Any = None
    mono_start: Optional[float] = None
    mono_end: Optional[float] = None
    ai_cursor: int = 0
    told: bool = False                     # its end is saved, its event and note are out

    def live(self) -> bool:
        return self.state == "running" and self.running is not None

    def settled(self) -> bool:
        return self.state != "running" and self.told

    def record(self) -> dict:
        return {k: getattr(self, k) for k in _PERSISTED}


def _of(task: "_Task", chat: ChatRef) -> bool:
    """Task *task* belongs to *chat*: the same uuid in the same chats folder
    (an old record with no folder: the uuid alone). Never by file name."""
    if not chat or not task.chat_uuid or task.chat_uuid != chat.uuid:
        return False
    return not task.chats_dir or chat_ref.folder_key(task.chats_dir) == chat.folder


def _shown(task: "_Task") -> str:
    """The state a reader is told: a task loaded as running whose process this
    server has not checked yet (before ``recover_at_start``) is "checking"."""
    return "checking" if task.state == "running" and task.running is None else task.state


class BgTasks:
    """Every background task of one relay folder."""

    def __init__(self, relay_dir) -> None:
        self.relay_dir = Path(relay_dir)
        self.folder = self.relay_dir / FOLDER
        self._cond = threading.Condition(threading.RLock())
        self._tasks: dict[str, _Task] = {}
        self._loaded = False

    # ------------------------------------------------------------ persistence
    @property
    def _registry(self) -> Path:
        return self.folder / "registry.json"

    def _spool_file(self, tid: str) -> Path:
        return self.folder / "spool" / f"{tid}.log"

    def spool_path(self, tid: str) -> Path:
        return self._spool_file(tid)

    def load(self) -> None:
        """Read the registry from disk (records only; tasks live here are kept)."""
        with self._cond:
            self._loaded = True
            try:
                raw = json.loads(self._registry.read_text(encoding="utf-8"))
                items = raw["tasks"]
                if not isinstance(items, list):
                    raise ValueError("tasks is not a list")
            except FileNotFoundError:
                return
            except (OSError, ValueError, KeyError, TypeError):
                aside = self._registry.with_name(f"registry.json.corrupt-{uuid.uuid4().hex[:6]}")
                try:
                    os.replace(self._registry, aside)
                except OSError:
                    aside = self._registry
                _log.warning("the background task registry could not be read; kept as %s and "
                             "started empty", aside.name)
                return
            for item in items:
                if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                    continue
                if item["id"] in self._tasks:
                    continue
                fields = {k: item.get(k) for k in _PERSISTED if k in item}
                try:
                    task = _Task(**{**{"chat": "", "chats_dir": "", "command": ""}, **fields})
                except TypeError:
                    continue
                task.notes = list(task.notes or [])
                task.told = task.state != "running"
                task.spool = bg_spool.Spool.open(self._spool_file(task.id))
                self._tasks[task.id] = task

    def _ensure(self) -> None:
        if not self._loaded:
            self.load()

    def save(self) -> None:
        """The whole registry, atomically (a crash leaves the old one whole)."""
        from server.core.file_replace import replace_waiting_for_readers
        with self._cond:
            self.folder.mkdir(parents=True, exist_ok=True)
            payload = {"version": 1, "tasks": [t.record() for t in self._tasks.values()]}
            fd, tmp = tempfile.mkstemp(dir=str(self.folder), prefix=".registry_", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(payload, fh, indent=1)
                replace_waiting_for_readers(tmp, str(self._registry))
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise

    def _save_quietly(self) -> None:
        try:
            self.save()
        except OSError:
            _log.warning("the background task registry could not be saved", exc_info=True)

    # ------------------------------------------------------------ start
    def start(self, *, chat: ChatRef, argv: list, command: str, cwd: str,
              env: Optional[dict] = None, inside_kill: Optional[list] = None,
              shell: str = "bash", tool_use_id: str = "", description: str = "") -> tuple:
        """Start *argv* for *chat*; ``(task id, replayed)``. A call the
        retried request replays (same chat, same tool call id, same command)
        returns its first task. Raises ``BgRefused`` (nothing started) past a
        cap or when the shell program itself cannot start (a command missing
        INSIDE the shell is the shell's own exit code, 127 for bash)."""
        with self._cond:
            self._ensure()
            self._cleanup_locked()
            if tool_use_id:
                for task in self._tasks.values():
                    if (_of(task, chat) and task.tool_use_id == tool_use_id
                            and task.command == command):
                        return task.id, True
            live = [t for t in self._tasks.values() if t.live()]
            in_chat = sum(1 for t in live if _of(t, chat))
            if in_chat >= MAX_RUNNING_PER_CHAT:
                raise BgRefused(f"{in_chat} background tasks are already running in this chat, "
                                f"the most one chat may run at once ({MAX_RUNNING_PER_CHAT}). "
                                "Stop one with task_stop first; nothing was started.")
            if len(live) >= MAX_RUNNING_PER_SERVER:
                raise BgRefused(f"{len(live)} background tasks are already running on this "
                                f"server, the most it runs at once ({MAX_RUNNING_PER_SERVER}). "
                                "Stop one with task_stop first; nothing was started.")
            tid = f"bg_{uuid.uuid4().hex[:12]}"
            try:
                spool = bg_spool.Spool.create(self._spool_file(tid))
            except OSError as exc:
                raise BgRefused(f"The output file could not be made ({exc}); nothing was "
                                "started.") from exc
            task = _Task(id=tid, chat=chat.name, chats_dir=str(chat.chats_dir), command=command,
                         chat_uuid=chat.uuid, description=description, shell=shell, cwd=cwd,
                         created=_iso(_now()), tool_use_id=tool_use_id, spool=spool,
                         stopper=_Stopper(), mono_start=time.monotonic())
            try:
                task.running = stoppable.start_command(
                    argv, cwd=cwd, env=env, inside_kill=inside_kill, keep=0,
                    on_output=lambda _stream, text: self._output(task, text))
            except OSError as exc:
                spool.delete()
                raise BgRefused(f"The command could not start ({exc}); nothing was "
                                "started.") from exc
            task.pid = task.running.proc.pid
            task.proc_started = stoppable.process_start_time(task.pid)
            self._tasks[tid] = task
            self._save_quietly()
            threading.Thread(target=self._watch, args=(task,), daemon=True,
                             name=f"bg-task-{tid}").start()
        self._changed(task)
        return tid, False

    def _output(self, task: _Task, text: str) -> None:
        task.spool.write(text)
        with self._cond:
            self._cond.notify_all()

    def _watch(self, task: _Task) -> None:
        try:
            run = stoppable.wait_command(task.running, cancel=task.stopper)
        except Exception:      # noqa: BLE001 -- the task still ends on the record
            _log.warning("a background task's watch failed", exc_info=True)
            run = stoppable.CommandRun(returncode=None, stopped=bool(task.stopped_by))
        self._finish(task, run)

    def _finish(self, task: _Task, run) -> None:
        with self._cond:
            if task.state != "running":
                return
            task.exit_code = run.returncode
            task.state = "stopped" if run.stopped else "exited"
            if not run.stopped:
                task.stopped_by = None             # it ended on its own as the Stop landed
            task.ended, task.mono_end = _iso(_now()), time.monotonic()
            task.notes = list(run.notes)
            task.lost_from = task.spool.lost_from
            note = not task.noted
            task.noted = True
            self._save_quietly()
            self._cond.notify_all()
        self._tell(task, note)

    def _tell(self, task: _Task, note: bool) -> None:
        """The end's event and note, then every waiter is released."""
        try:
            self._changed(task)
            if note:
                self._note(task)
        finally:
            with self._cond:
                task.told = True
                self._cond.notify_all()

    # ------------------------------------------------------------ read
    def _get(self, tid: str) -> Optional[_Task]:
        with self._cond:
            self._ensure()
            return self._tasks.get(tid)

    def read(self, tid: str, since: Optional[int] = None, wait_sec: float = 0,
             until: Optional[str] = None, cancel: Any = None) -> ReadOut:
        """The output of task *tid* from the cursor *since* (None: where the
        AI's last read ended). *wait_sec* (capped at ``MAX_WAIT_SEC``) waits
        for the task to end, or for *until* (a regular expression; ``re.error``
        is raised before any wait) to appear; the turn's Stop (*cancel*) ends
        the wait at once. *until* is searched to the END of the output, not
        one read's window; the read then starts at the window that matched.
        Raises ``KeyError`` for an unknown id."""
        pattern = re.compile(until) if until else None
        task = self._get(tid)
        if task is None:
            raise KeyError(tid)
        follow = since is None
        start = task.ai_cursor if follow else max(0, int(since))
        wait = max(0.0, float(wait_sec or 0))
        out = ReadOut(task_id=tid, command=task.command, until=until, asked_since=start,
                      capped=wait > MAX_WAIT_SEC, wait_cap=MAX_WAIT_SEC)
        deadline = time.monotonic() + min(wait, MAX_WAIT_SEC)
        scan, hit = start, None
        while True:
            state = task.state
            if pattern is not None:
                hit, scan = self._scan(task, pattern, scan)
            left = deadline - time.monotonic()
            if hit is not None or state != "running" or left <= 0 or not task.live():
                if task.state != state:
                    continue                       # it ended during this pass: look once more
                break
            if stoppable.stop_requested(cancel):
                out.stopped_wait = True
                break
            with self._cond:
                self._cond.wait(min(0.1, left))
        while True:            # a task that ended during this read gives its last bytes too
            state = task.state
            got = task.spool.read(start if hit is None else hit, READ_MAX_BYTES,
                                  whole_lines=(state == "lost"))
            if task.state == state:
                break
        out.matched = hit is not None
        if hit is not None and got.start > start:
            out.passed_over = (start, got.start)
        for name in ("text", "start", "next", "skipped", "past_end", "gone", "lost_from", "more"):
            setattr(out, name, getattr(got, name))
        out.total = task.spool.total
        if follow:
            task.ai_cursor = got.next
        v = self._view(task, tail=False)
        out.state, out.exit_code, out.stopped_by = v["state"], v["exit_code"], v["stopped_by"]
        out.run_seconds = v["run_seconds"]
        return out

    @staticmethod
    def _scan(task: _Task, pattern, scan: int) -> tuple:
        """``(start of the first window holding a match, or None; where the
        next scan resumes)`` -- window after window to the end of the output,
        each overlapping the last by ``_UNTIL_OVERLAP`` bytes."""
        while True:
            w = task.spool.read(scan, READ_MAX_BYTES)
            if w.text and pattern.search(w.text):
                return w.start, scan
            if not w.more or w.next <= scan:
                return None, scan
            scan = max(w.start + 1, w.next - _UNTIL_OVERLAP)

    def wait_end(self, tid: str, timeout: float) -> bool:
        """True once task *tid* is no longer running (within *timeout*)."""
        task = self._get(tid)
        if task is None:
            return False
        with self._cond:
            return self._cond.wait_for(task.settled, timeout)

    # ------------------------------------------------------------ views
    def _run_seconds(self, task: _Task) -> int:
        if task.mono_start is not None:
            end = task.mono_end if task.mono_end is not None else time.monotonic()
            return max(0, int(end - task.mono_start))
        began, ended = _parse(task.created), _parse(task.ended)
        if began is None:
            return 0
        return max(0, int(((ended or _now()) - began).total_seconds()))

    def _view(self, task: _Task, tail: bool = True) -> dict:
        view = {"id": task.id, "chat": task.chat, "command": task.command,
                "description": task.description, "shell": task.shell, "state": _shown(task),
                "exit_code": task.exit_code, "stopped_by": task.stopped_by, "pid": task.pid,
                "started_at": task.created, "ended_at": task.ended,
                "run_seconds": self._run_seconds(task),
                "output_bytes": task.spool.total if task.spool else 0,
                "dropped_bytes": task.spool.dropped if task.spool else 0,
                "notes": list(task.notes)}
        if tail:
            view["last_lines"] = (task.spool.last_lines(NOTE_TAIL_LINES, NOTE_TAIL_CHARS,
                                                        whole_lines=task.state == "lost")
                                  if task.spool else "")
        return view

    def view(self, tid: str) -> Optional[dict]:
        task = self._get(tid)
        return self._view(task) if task is not None else None

    def _mine(self, chat: Optional[ChatRef]) -> list:
        """Chat *chat*'s tasks; each one's file name brought up to date (a rename)."""
        with self._cond:
            self._ensure()
            tasks = [t for t in self._tasks.values() if _of(t, chat)]
            for task in tasks:
                if chat.name and task.chat != chat.name:
                    task.chat = chat.name
        return tasks

    def list_for_chat(self, chat: Optional[ChatRef]) -> list:
        tasks = self._mine(chat)
        return [self._view(t) for t in sorted(tasks, key=lambda t: t.created)]

    def list_all(self) -> list:
        with self._cond:
            self._ensure()
            tasks = list(self._tasks.values())
        return [self._view(t) for t in sorted(tasks, key=lambda t: t.created)]

    def owns(self, tid: str, chat: Optional[ChatRef]) -> bool:
        return any(t.id == tid for t in self._mine(chat))

    # ------------------------------------------------------------ stop
    def stop(self, tid: str, by: str) -> str:
        """End task *tid* and its whole tree: "stopped", "already stopped"
        (another Stop got there first: one stop), "already ended", "checking"
        (loaded before the start-up check; nothing was done), "unknown"."""
        task = self._get(tid)
        if task is None:
            return "unknown"
        with self._cond:
            if _shown(task) == "checking":
                return "checking"
            if not task.live():
                return "already ended"
            first = task.stopped_by is None
            if first:
                task.stopped_by = by
                task.stopper.cancelled = True
            self._cond.wait_for(task.settled, _STOP_WAIT_S)
            if task.state == "running":
                return "still stopping"
            if first and task.state == "stopped":
                return "stopped"
            return "already stopped" if task.state == "stopped" else "already ended"

    def _stop_many(self, tasks: list, by: str) -> None:
        with self._cond:
            live = [t for t in tasks if t.live()]     # a "checking" record has no process here
            for task in live:
                if task.stopped_by is None:
                    task.stopped_by = by
                    task.stopper.cancelled = True
            self._cond.wait_for(lambda: all(t.settled() for t in live), _STOP_WAIT_S)

    def shutdown(self, by: str = "server shutdown") -> None:
        """End every task this process runs (Ctrl-C)."""
        with self._cond:
            live = [t for t in self._tasks.values() if t.live()]
        self._stop_many(live, by)
        self._save_quietly()

    def delete_chat(self, chat: ChatRef) -> None:
        """The chat is deleted: its tasks end with no end note (whether or not
        its file is gone yet), their records and spools go with it."""
        mine = self._mine(chat)
        with self._cond:
            for task in mine:
                task.noted = True                     # the chat is going: nothing to tell
        self._stop_many(mine, "chat deleted")
        with self._cond:
            for task in mine:
                self._tasks.pop(task.id, None)
                if task.spool is not None:
                    task.spool.delete()
            self._save_quietly()

    # ------------------------------------------------------------ restart
    def recover_at_start(self) -> list:
        """Report every task a previous server left running as lost (with its
        last output) and end an orphan whose pid AND start time match. The
        lost tasks' ids."""
        with self._cond:
            self.load()
            stale = [t for t in self._tasks.values() if t.state == "running" and t.running is None]
        for task in stale:
            task.orphan_ended = stoppable.end_tree_by_pid(task.pid, task.proc_started) is not None
        with self._cond:
            for task in stale:
                task.state, task.ended = "lost", _iso(_now())
                task.noted = True
            self._cleanup_locked()
            self._save_quietly()
        for task in stale:
            self._tell(task, True)
        return [t.id for t in stale]

    def _cleanup_locked(self) -> None:
        now = _now()
        for task in list(self._tasks.values()):
            ended = _parse(task.ended)
            if task.state == "running" or ended is None:
                continue
            if (now - ended).total_seconds() > ENDED_KEEP_S:
                self._tasks.pop(task.id, None)
                (task.spool or bg_spool.Spool.open(self._spool_file(task.id))).delete()

    # ------------------------------------------------------------ telling
    def _name_now(self, task: _Task) -> Optional[str]:
        """The file name task *task*'s chat has now (a rename is followed by
        its uuid), or None when the chat is gone or cannot be found."""
        name = chat_ref.current_name(task.chats_dir, task.chat_uuid, hint=task.chat)
        if name and name != task.chat:
            with self._cond:
                task.chat = name
        return name

    def _changed(self, task: _Task) -> None:
        name = self._name_now(task)
        if name is None:
            return                                   # a deleted chat keeps no events
        from server.engine_rebuild import work_store
        work_store.notify(task.chats_dir, name,
                          {"what": "task", "task_id": task.id, "state": task.state})

    def _note(self, task: _Task) -> None:
        from server.engine_rebuild import model_notes
        try:
            name = self._name_now(task)
            if name is not None:
                model_notes.add_note(name, self.note_text(task), persist_dir=task.chats_dir,
                                     source="bg_task")
        except Exception:      # noqa: BLE001 -- the task's end is on the record either way
            _log.warning("the end note of %s could not be queued", task.id, exc_info=True)

    def note_text(self, task: _Task) -> str:
        return note_words(task, self._run_seconds(task), NOTE_TAIL_LINES, NOTE_TAIL_CHARS)


# ---------------------------------------------------------------- per relay folder

_instances: dict = {}
_instances_lock = threading.Lock()


def _key(relay_dir) -> str:
    return os.path.normcase(os.path.abspath(str(relay_dir)))


def instance(relay_dir=None) -> Optional[BgTasks]:
    """The tasks of *relay_dir* (None: the open project's relay folder), or
    None when there is no relay folder."""
    if relay_dir is None:
        try:
            from server.routes.shared_state import state
            relay_dir = getattr(state, "relay_dir", None)
        except Exception:      # noqa: BLE001
            relay_dir = None
    if not relay_dir:
        return None
    with _instances_lock:
        key = _key(relay_dir)
        if key not in _instances:
            _instances[key] = BgTasks(relay_dir)
        return _instances[key]


def chat_of_session(session_id) -> Optional[ChatRef]:
    """The chat the answer *session_id* belongs to: the steer binding of an
    answer that holds its chat, else the chat its stream named
    (``answer_chats``, sbsfix-a: Regenerate, Edit and Resume take no hold).
    None when neither names one, or the chat file carries no uuid yet."""
    if not session_id:
        return None
    try:
        from server import chatsync_steer
        from server.engine_rebuild import answer_chats
        inbox = chatsync_steer.inbox_of(session_id)
        chat = inbox.bound_chat(str(session_id))
        if chat and inbox.persist_dir is not None:
            return chat_ref.ref_of(str(inbox.persist_dir), chat)
        noted = answer_chats.chat_of(str(session_id))
        return chat_ref.ref_of(noted[0], noted[1]) if noted else None
    except Exception:          # noqa: BLE001
        _log.warning("the chat of this answer could not be read", exc_info=True)
        return None


def shutdown_all() -> None:
    """Ctrl-C: end every background task of every relay folder. Never raises."""
    with _instances_lock:
        regs = list(_instances.values())
    for reg in regs:
        try:
            reg.shutdown()
        except Exception:      # noqa: BLE001
            _log.warning("background tasks could not all be ended", exc_info=True)


def recover_at_start(relay_dir) -> list:
    """Server start: report the tasks a previous run left running. Never raises."""
    try:
        reg = instance(relay_dir)
        return reg.recover_at_start() if reg is not None else []
    except Exception:          # noqa: BLE001
        _log.warning("background tasks could not be recovered", exc_info=True)
        return []


def delete_chat_tasks(chats_dir, chat_uuid, relay_dir=None) -> None:
    """The chat *chat_uuid* of the chats folder *chats_dir* was deleted: end
    and forget its tasks. Never raises."""
    if not chats_dir or not chat_uuid:
        return
    try:
        reg = instance(relay_dir)
        if reg is not None:
            reg.delete_chat(ChatRef(str(chats_dir), str(chat_uuid)))
    except Exception:          # noqa: BLE001
        _log.warning("the background tasks of a deleted chat could not be ended", exc_info=True)
