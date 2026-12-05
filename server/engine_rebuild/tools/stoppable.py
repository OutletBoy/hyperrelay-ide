"""stoppable.py -- commands and waits a tool runs that end when the person presses Stop.

Plan: docs/PLANS/ide-chat-experience/2026-10-29-stopall-a-stop-ends-all-server-work.md
(item 3, plan check folds 3-5; job stopall-d).
Guide: docs/Master-Project-Guide/rebuild/backend/turn-cancel.md ("Tools").

Why: bash, PowerShell and the REPL ran their command with ``subprocess.run``
and ``sleep`` with ``time.sleep``, so a Stop waited for them to end on their
own -- up to their time limit, minutes. And on Windows a time limit could hang
anyway: after killing the shell, ``subprocess.run`` reads the output to its end,
and a grandchild still holding the output pipe keeps it open.

What: ``run_command`` starts the command, reads its output in two reader
threads, and watches the turn's Stop (``ctx.cancel.cancelled``) every
``POLL_S``. On Stop (or the time limit) the WHOLE process tree ends --
``taskkill /T /F`` on Windows, the command's own process group on POSIX (it
starts in a new session); no new dependency -- and the output read then waits
at most ``DRAIN_S`` more, so a survivor holding the pipe cannot hang the tool.
A command run inside WSL is ended inside Linux too (``inside_kill``, built by
``shell_provider.build_stoppable_argv``), or the result says it could not be.
A command that ends in the same instant as a Stop keeps its result: its exit
is read before the Stop is. ``pause`` is ``sleep``'s wait, ending at once on Stop.

Every process ended here is the command's own tree: the shell this module
started and what it started. Nothing else is ever stopped.

Output (resultorder O5-O7): a time limit returns what the command printed, as
Stop does; output is decoded UTF-8 first, then the locale, then UTF-8 with
replacement marks, so no byte can crash the tool after the command ran; each
stream keeps its first and last ``KEEP_BYTES`` and names what fell between.

Live output (liveout B1): ``run_command(on_output=...)`` also hands each chunk,
as text, to a callback while the command runs (``tool_progress.sink``: the
turn's live channel). The result is the same with or without it.
"""
from __future__ import annotations

import codecs
import collections
import dataclasses
import locale
import os
import signal
import subprocess
import sys
import threading
import time
from typing import Any, Optional

from server.engine_rebuild.tool_base import ToolResult
from server.engine_rebuild.tools import win_tree

__all__ = [
    "CommandRun", "DRAIN_S", "KEEP_BYTES", "KILL_WAIT_S", "POLL_S", "RunningCommand",
    "command_result", "decode_output", "end_tree_by_pid", "pause", "process_start_time",
    "run_command", "start_command", "stop_requested", "wait_command",
]

#: How often a running command or wait looks at the turn's Stop.
POLL_S: float = 0.05
#: After the command ended (or was ended), how long its output read may still
#: wait for the pipes to close -- a grandchild holding them cannot hang the tool.
DRAIN_S: float = 2.0
#: The longest a tree kill, or the WSL kill inside Linux, may take.
KILL_WAIT_S: float = 5.0

_WINDOWS = sys.platform == "win32"


def stop_requested(cancel: Any) -> bool:
    """True when the turn's Stop *cancel* (anything with ``cancelled``) is set."""
    return bool(getattr(cancel, "cancelled", False))


@dataclasses.dataclass
class CommandRun:
    """What a command did. ``returncode`` is None when it never started or its
    exit could not be read; ``notes`` are plain sentences for the result."""

    stdout: str = ""
    stderr: str = ""
    returncode: Optional[int] = None
    timed_out: bool = False
    stopped: bool = False
    started: bool = True
    notes: list = dataclasses.field(default_factory=list)


#: The most of one output stream kept at each end (resultorder O7): the first
#: and the last KEEP_BYTES; what falls between is counted, named and dropped.
#: The pipe is still read to its end, so the command never blocks on it.
KEEP_BYTES: int = 4 * 1024 * 1024


def _newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")   # universal newlines


def _decode(parts: tuple, encoding: str, errors: str = "strict") -> tuple:
    return tuple(p.decode(encoding, errors) for p in parts)


def _locale_encoding() -> str:
    # getencoding() is the ANSI code page even in Python's UTF-8 mode, where
    # getpreferredencoding() would only repeat the UTF-8 step (review nit 1).
    enc = getattr(locale, "getencoding", None)
    return (enc() if enc else locale.getpreferredencoding(False)) or "utf-8"


def _decoded(parts: tuple) -> tuple:
    """Decode *parts* of one stream alike (resultorder O6): UTF-8 first; the
    locale's encoding when the bytes are not UTF-8; UTF-8 with replacement
    marks when that fails too. No decode error reaches the tool."""
    try:
        return _decode(parts, "utf-8")
    except UnicodeDecodeError:
        pass
    try:
        return _decode(parts, _locale_encoding())
    except (UnicodeDecodeError, LookupError):
        return _decode(parts, "utf-8", "replace")


class _LiveText:
    """One stream's chunks as text for ``on_output`` (liveout B1), decoded
    incrementally with ``_decoded``'s rule -- UTF-8, then the locale, then
    UTF-8 with replacement marks -- so a character split across two reads
    arrives whole. The rule is chosen once per stream, at its first bad byte:
    a stream that is not UTF-8 from its start reads exactly as its final text;
    one that turns non-UTF-8 part-way switches from that chunk on (the final
    text, decoded whole, is the record). Never raises: a callback that fails
    is dropped and the command goes on."""

    def __init__(self, stream: str, on_output) -> None:
        self._stream, self._out = stream, on_output
        self._dec = codecs.getincrementaldecoder("utf-8")("strict")
        self._rule = 0                          # 0 UTF-8, 1 the locale, 2 replacement marks

    def _decode(self, chunk: bytes, final: bool) -> str:
        while True:
            try:
                return self._dec.decode(chunk, final)
            except (UnicodeDecodeError, LookupError):
                chunk = self._dec.getstate()[0] + chunk   # nothing of it was returned yet
                self._rule += 1
                enc, errors = ((_locale_encoding(), "strict") if self._rule == 1
                               else ("utf-8", "replace"))
                try:
                    self._dec = codecs.getincrementaldecoder(enc)(errors)
                except LookupError:
                    self._rule = 2
                    self._dec = codecs.getincrementaldecoder("utf-8")("replace")

    def feed(self, chunk: bytes, final: bool = False) -> None:
        if self._out is None:
            return
        try:
            text = self._decode(chunk, final)
            if text:
                self._out(self._stream, text)
        except Exception:
            self._out = None                    # live output is a view; the command goes on


def decode_output(data: bytes) -> str:
    """A command's whole output as text, universal newlines; never raises."""
    return _newlines(_decoded((data,))[0])


def _utf8_lead_len(byte: int) -> int:
    return 2 if 0xC0 <= byte < 0xE0 else 3 if 0xE0 <= byte < 0xF0 else 4 if 0xF0 <= byte < 0xF8 else 1


def _ends_text(head: bytes, tail: bytes) -> tuple:
    """Decode a stream's two kept ends; a character the cut split becomes one
    replacement mark (the head's last bytes, the tail's first)."""
    split_head = b""
    for i in range(len(head) - 1, max(-1, len(head) - 4), -1):
        if head[i] & 0xC0 != 0x80:                       # a lead byte or plain ASCII
            if len(head) - i < _utf8_lead_len(head[i]):
                head, split_head = head[:i], head[i:]
            break
    skip = 0
    while skip < min(3, len(tail)) and tail[skip] & 0xC0 == 0x80:
        skip += 1
    first, last = _decoded((head, tail[skip:]))
    mark = "�"
    return (_newlines(first) + (mark if split_head else ""),
            (mark if skip else "") + _newlines(last))


class _Reader(threading.Thread):
    """Reads one pipe to its end in chunks, so what arrived is kept even when
    the read is given up. Keeps at most the first and the last ``KEEP_BYTES``
    (counted in ``dropped``), so a flooding command cannot take the memory."""

    def __init__(self, pipe, stream: str = "stdout", on_output=None,
                 keep: Optional[int] = None) -> None:
        super().__init__(daemon=True)
        self._pipe = pipe
        self._keep = KEEP_BYTES if keep is None else keep   # 0: the callback keeps it (bg_spool)
        self._lock = threading.Lock()   # text() may read while a survivor still writes
        self.head = bytearray()
        self.tail: collections.deque = collections.deque()
        self._tail_len = 0
        self.dropped = 0
        self._live = _LiveText(stream, on_output) if on_output is not None else None

    def run(self) -> None:
        try:
            while True:
                chunk = self._pipe.read1(65536)
                if not chunk:
                    break
                with self._lock:
                    self._take(chunk)
                if self._live is not None:
                    self._live.feed(chunk)
        except (OSError, ValueError):
            pass
        finally:
            if self._live is not None:
                self._live.feed(b"", final=True)   # a last split character, as text() reads it

    def _take(self, chunk: bytes) -> None:
        room = self._keep - len(self.head)
        if room > 0:
            self.head += chunk[:room]
            chunk = chunk[room:]
        if not chunk:
            return
        self.tail.append(chunk)
        self._tail_len += len(chunk)
        while self._tail_len > self._keep:
            excess, first = self._tail_len - self._keep, self.tail[0]
            if len(first) <= excess:
                self.tail.popleft()
                cut = len(first)
            else:
                self.tail[0], cut = first[excess:], excess
            self._tail_len -= cut
            self.dropped += cut

    def text(self) -> str:
        with self._lock:
            head, tail, dropped = bytes(self.head), b"".join(self.tail), self.dropped
        if not dropped:
            return decode_output(head + tail)
        first, last = _ends_text(head, tail)
        return f"{first}\n[... {dropped} bytes of output were dropped from the middle ...]\n{last}"


def _size(n: int) -> str:
    mib = 1024 * 1024
    if n >= mib and n % mib == 0:
        return f"{n // mib} MB"
    if n >= 1024 and n % 1024 == 0:
        return f"{n // 1024} KB"
    return f"{n} bytes"


def _drop_note(readers: list) -> Optional[str]:
    """The one note naming what the reader's ceiling dropped, or None."""
    names = [(r.dropped, name) for r, name in zip(readers, ("STDOUT", "STDERR"))
             if r.dropped and r._keep]              # keep 0: its callback kept it all
    if not names:
        return None
    keep = _size(readers[0]._keep)
    if len(names) == 1:
        n, name = names[0]
        return (f"{n} bytes of output were dropped from the middle of {name}; the first and "
                f"last {keep} of it were kept.")
    return (f"{names[0][0]} bytes of output were dropped from the middle of STDOUT and "
            f"{names[1][0]} from the middle of STDERR; the first and last {keep} of each "
            "were kept.")


def _popen(argv: list, cwd: str, env: Optional[dict]) -> subprocess.Popen:
    kwargs: dict = {}
    if not _WINDOWS:
        kwargs["start_new_session"] = True      # its own process group: the tree to end
    return subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, **kwargs)


_CHILDREN_LEFT = "Its child processes could not be ended; they may still be running."


def _taskkill_argv(pid: int) -> list:
    """The Windows tree kill of *pid*: the root and every process under it."""
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    path = os.path.join(root, "System32", "taskkill.exe")
    return [path if os.path.isfile(path) else "taskkill", "/T", "/F", "/PID", str(pid)]


def _kill_tree(pid: int, notes: list) -> None:
    """End the tree rooted at *pid* (the caller has made sure it is ours).
    On Windows the tree is paused first (``win_tree.freeze``): ``taskkill``
    ends one process at a time, children first, and a shell whose child ended
    first would run its next command -- or start a process the kill never
    sees -- before its own turn came (stopall-d-fix2). On POSIX the command
    leads its own process group (``start_new_session``)."""
    if _WINDOWS:
        frozen = win_tree.freeze(pid)
        try:
            done = subprocess.run(_taskkill_argv(pid), capture_output=True,
                                  timeout=KILL_WAIT_S, check=False,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            ended = done.returncode == 0        # non-zero: a child it could not end, or no tree
        except (OSError, subprocess.SubprocessError):
            ended = False
        finally:
            left = win_tree.end_frozen(frozen)  # what the kill missed; never left paused
        if not ended or left:
            notes.append(_CHILDREN_LEFT)
    else:
        try:
            os.killpg(pid, signal.SIGKILL)      # the group outlives its leader
        except ProcessLookupError:              # the whole group is already gone
            pass
        except PermissionError:
            notes.append(_CHILDREN_LEFT)


def _end_tree(proc: subprocess.Popen, notes: list) -> None:
    """End *proc* and everything it started. A tree kill that failed or was
    refused leaves the may-still-be-running note: nothing is called ended that
    was not (stopall-d-fix item 5)."""
    if not _WINDOWS or proc.poll() is None:     # Windows finds the tree through its live root
        _kill_tree(proc.pid, notes)
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=KILL_WAIT_S)
    except subprocess.TimeoutExpired:
        notes.append("The command did not end when it was told to; it may still be running.")


def _end_inside(inside_kill: Optional[list], notes: list) -> None:
    """WSL: end the command inside Linux too (killing wsl.exe does not)."""
    if not inside_kill:
        return
    try:
        done = subprocess.run(inside_kill, capture_output=True, timeout=KILL_WAIT_S, check=False,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        ok = done.returncode == 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    if not ok:
        notes.append("The command could not be ended inside Linux (WSL); it may still be "
                     "running there.")


def _drain(readers: list, notes: list, ended: bool) -> None:
    """Wait for the output pipes to close -- at most ``DRAIN_S`` once the
    command has been ended."""
    end = time.monotonic() + DRAIN_S
    for reader in readers:
        reader.join(max(0.0, end - time.monotonic()))
    if any(r.is_alive() for r in readers) and ended:
        notes.append("A process the command started is still holding its output and may "
                     "still be running.")


def run_command(argv: list, *, cwd: str, env: Optional[dict], timeout: Optional[float],
                cancel: Any = None, inside_kill: Optional[list] = None,
                on_output: Any = None) -> CommandRun:
    """Run *argv* until it ends, the person presses Stop (*cancel*), or
    *timeout* seconds pass (None: no limit). Raises ``OSError`` when the
    command cannot start, as ``subprocess.run`` did. *on_output* (liveout B1):
    called from the reader threads as ``(stream, text)`` -- "stdout" or
    "stderr" -- with each chunk as it is read; the result is the same with or
    without it, and a callback that raises is dropped, never the command."""
    if stop_requested(cancel):
        return CommandRun(stopped=True, started=False)
    try:                                 # before the start: a raise here leaves no process
        deadline = None if timeout is None else time.monotonic() + timeout
    except OverflowError:                # a limit past any clock is no limit (shellrecord)
        deadline = None
    running = start_command(argv, cwd=cwd, env=env, inside_kill=inside_kill,
                            on_output=on_output)
    return wait_command(running, cancel=cancel, deadline=deadline)


@dataclasses.dataclass
class RunningCommand:
    """A started command and its two output readers (``start_command``)."""

    proc: subprocess.Popen
    readers: list
    inside_kill: Optional[list] = None


def start_command(argv: list, *, cwd: str, env: Optional[dict], inside_kill: Optional[list] = None,
                  on_output: Any = None, keep: Optional[int] = None) -> RunningCommand:
    """Start *argv* with its output read in two threads and hand it back at
    once; ``wait_command`` watches it to its end. *keep*: the bytes of each
    stream kept in memory at each end (None: ``KEEP_BYTES``; 0 when
    *on_output* keeps the output, as a background run's spool does). Raises
    ``OSError`` when the command cannot start."""
    proc = _popen(argv, cwd, env)
    readers = [_Reader(proc.stdout, "stdout", on_output, keep),
               _Reader(proc.stderr, "stderr", on_output, keep)]
    for reader in readers:
        reader.start()
    return RunningCommand(proc, readers, inside_kill)


def wait_command(running: RunningCommand, *, cancel: Any = None,
                 deadline: Optional[float] = None) -> CommandRun:
    """Watch *running* until it ends, *cancel* is set, or the monotonic
    *deadline* passes; on the last two its whole tree is ended. Then its output
    is drained and the result read, as ``run_command`` returns it."""
    proc, readers, inside_kill = running.proc, running.readers, running.inside_kill
    run = CommandRun()
    try:
        while True:
            if proc.poll() is None:
                try:
                    proc.wait(timeout=POLL_S)
                except subprocess.TimeoutExpired:
                    pass
            # The exit is read first: a command that ends as Stop lands keeps
            # its result. Its pipes close with it -- unless a process it left
            # behind holds them, which Stop and the time limit still reach.
            if proc.poll() is not None:
                for reader in readers:
                    reader.join(POLL_S)
                if not any(r.is_alive() for r in readers):
                    break
            if stop_requested(cancel):
                run.stopped = True
            elif deadline is not None and time.monotonic() >= deadline:
                run.timed_out = True
            else:
                continue
            _end_inside(inside_kill, run.notes)
            _end_tree(proc, run.notes)
            break
    finally:
        if proc.poll() is None:                 # an error on the way: never leave it running
            _end_tree(proc, run.notes)
        _drain(readers, run.notes, ended=run.stopped or run.timed_out)
        for pipe in (proc.stdout, proc.stderr):
            if not any(r.is_alive() and r._pipe is pipe for r in readers):
                pipe.close()
    run.stdout, run.stderr = readers[0].text(), readers[1].text()
    note = _drop_note(readers)
    if note:
        run.notes.append(note)
    run.returncode = proc.returncode
    return run


def _format_output(stdout: str, stderr: str, exit_code: Any) -> str:
    return (
        f"STDOUT:\n{stdout}\n\n"
        f"STDERR:\n{stderr}\n"
        f"EXIT CODE: {exit_code}"
    )


def command_result(run: CommandRun, *, what: str, timeout: Any) -> ToolResult:
    """The tool result for *run*; *what* names it ("bash command", "repl snippet")."""
    notes = "".join("\n\n" + n for n in run.notes)
    if run.stopped and not run.started:
        return ToolResult(content=(f"Stopped by the person before this {what} started, so it "
                                   f"did not run."), is_error=True)
    if run.stopped:
        body = _format_output(run.stdout, run.stderr, run.returncode)
        return ToolResult(content=(f"Stopped by the person: this {what} was ended before it "
                                   f"finished. What it printed until then:\n\n{body}{notes}"),
                          is_error=True)
    if run.timed_out:  # what it printed is kept, as on Stop (resultorder O5)
        body = _format_output(run.stdout, run.stderr, run.returncode)
        return ToolResult(content=(f"Time limit reached: this {what} ran past its limit of "
                                   f"{timeout}s and was ended. What it printed until then:"
                                   f"\n\n{body}{notes}"), is_error=True)
    body = _format_output(run.stdout, run.stderr, run.returncode)
    return ToolResult(content=body + notes, is_error=(run.returncode != 0))


def process_start_time(pid: Any) -> Optional[int]:
    """When the live process *pid* started (an opaque number, equal for the
    same process every time it is read), or None when no such process runs or
    its start cannot be read. Windows: its creation time; POSIX: the start
    tick in ``/proc/<pid>/stat`` (None where there is no ``/proc``, so a kill
    by pid is never made there)."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return None
    if _WINDOWS:
        return win_tree.start_time(pid)
    try:
        with open(f"/proc/{pid}/stat", "rb") as fh:
            fields = fh.read().rsplit(b")", 1)[1].split()
    except (OSError, IndexError):
        return None
    if not fields or fields[0] in (b"Z", b"X"):          # a zombie is not running
        return None
    try:
        return int(fields[19])                           # field 22: starttime
    except (IndexError, ValueError):
        return None


def end_tree_by_pid(pid: Any, started: Any) -> Optional[list]:
    """End the tree rooted at *pid* ONLY when the process running under that
    pid now started at *started* -- the same process the caller started, never
    another program that took its pid after a restart. The notes of the kill
    (``[]``: ended), or None when nothing was ended because the start time did
    not match, was not stored, or no such process runs."""
    if started is None:
        return None
    now = process_start_time(pid)
    if now is None or now != started:
        return None
    notes: list = []
    _kill_tree(pid, notes)
    return notes


def pause(seconds: float, cancel: Any) -> float:
    """Wait *seconds*, ending at once on Stop; the seconds actually waited.
    With no Stop to watch it is a plain ``time.sleep``."""
    if cancel is None:
        time.sleep(seconds)
        return seconds
    began = time.monotonic()
    end = began + seconds
    while True:
        left = end - time.monotonic()
        if left <= 0:                           # the time ran out first: done, not stopped
            return seconds
        if stop_requested(cancel):
            return time.monotonic() - began
        time.sleep(min(POLL_S, left))
