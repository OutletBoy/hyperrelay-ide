"""ide_write_ledger -- the IDE's own file writes, noted so a shell command is not
blamed for them.

Plan: docs/PLANS/ide-product/2026-12-02-toolsfirst-the-ides-tools-work-like-claude-codes.md (S2).
Guide: docs/Master-Project-Guide/rebuild/backend/ide-write-ledger.md.

Why: the shell recorder (tools/bash_mutation_recorder.py) learns what a command
changed by comparing the working folder before and after it. Anything else that
writes a file in that window -- the person saving in the editor, an edit tool in
another chat, an undo -- would be recorded as the command's, and undoing the
command would then undo the person's work. Each IDE write path notes its writes
here; the recorder leaves out every change the ledger explains.

What a note holds: the file's place (resolved, case-folded) and what a stat says
about it once written -- size, modified time and file id -- or "gone". Nothing is
read: a note costs one stat, so the hot write paths pay almost nothing. A
"pending" note goes down BEFORE a write and the state note after it, so a
recorder looking between the two still sees the IDE at work. A "tree" note
(the file tree's delete, paste, create or rename) covers the folder and everything
below it: a file GONE below it is the IDE's; one that exists is the IDE's only when
a state note says the IDE left it exactly so (``note_tree_done`` takes those after
a paste, a create or a rename), otherwise the recorder names it ("tree").

Recording windows: each shell recorder opens a window (``open_window``) for its
chat and working folder before its first look; it lasts until its second look
ends. A change made while another window on the same folder, or one inside or
around it, was open (another chat's command, or this chat's own in the
background) cannot be told apart by any stat, so the recorder names it and keeps
no undo record for it (``overlapping``). Windows are compared on the monotonic
clock, so a wall-clock step never hides one.

The ledger cannot tell an outside program's write from the command's: no stat
can. That guarantee lives in undo instead -- a shell change is restored only
while the file still holds what the command left (revert_engine_redux's drift
gate). Bounded: the newest ``_MAX_NOTES`` notes are kept, in memory only (a
recording window lives inside one server run). Never raises into a write path.
"""
from __future__ import annotations

import collections
import contextlib
import dataclasses
import logging
import os
import threading
import time
import weakref
from typing import Iterable, Optional

from server.pathguard import is_within_lexical

__all__ = ["GONE", "PENDING", "TREE", "Window", "close_window", "file_state", "judge", "key_of",
           "mark", "note_pending", "note_tree", "note_tree_done", "note_write", "note_writes",
           "open_window", "open_windows", "overlapping", "remove", "replace", "since", "writing"]

_log = logging.getLogger(__name__)

#: Notes kept. One shell call's window rarely sees more than a few; an undo of a
#: big chat or a pasted folder may write thousands, so the bound is generous.
_MAX_NOTES = 20_000
#: Files ``note_tree_done`` notes below one folder; past it the rest are named, never lost.
_MAX_TREE_FILES = 5_000

GONE = ("gone",)
PENDING = ("pending",)
TREE = ("tree",)

_lock = threading.Lock()
_notes: collections.deque = collections.deque(maxlen=_MAX_NOTES)


def mark() -> float:
    """The start of a recording window: pass it to ``since``."""
    return time.monotonic()


def key_of(path) -> str:
    """The one spelling both sides compare: resolved (links followed) and case-folded."""
    return os.path.normcase(os.path.realpath(os.fspath(path)))


def file_state(st: Optional[os.stat_result]) -> tuple:
    """What a stat says about a file's content, or ``GONE`` for no file."""
    if st is None:
        return GONE
    return ("file", st.st_size, st.st_mtime_ns, st.st_ino)


def _stat(path) -> Optional[os.stat_result]:
    try:
        return os.stat(path)
    except OSError:
        return None


def _add(path, state: Optional[tuple]) -> None:
    try:
        key = key_of(path)
        if state is None:
            state = file_state(_stat(key))
        with _lock:
            _notes.append((time.monotonic(), key, state))
    except Exception:  # noqa: BLE001 -- bookkeeping never breaks a write
        _log.debug("ide write ledger: a note was not taken for %r", path, exc_info=True)


def note_pending(paths: Iterable) -> None:
    """Before a write: these files are about to change at the IDE's hand."""
    for path in paths:
        _add(path, PENDING)


def note_write(path) -> None:
    """After a write (or a delete): the file as the IDE left it."""
    _add(path, None)


def note_writes(paths: Iterable) -> None:
    for path in paths:
        _add(path, None)


def note_tree(*paths) -> None:
    """A folder-level operation (the file tree's delete or paste, a create, a
    rename): the IDE's, whatever changes at or below each path in the window."""
    for path in paths:
        _add(path, TREE)


def note_tree_done(*paths) -> None:
    """After a paste, a create or a rename: the state of every file at or below
    each path, so the recorder can tell the IDE's files from a command's change
    inside the same folder. Links are not followed; bounded by ``_MAX_TREE_FILES``."""
    for path in paths:
        try:
            top = os.fspath(path)
            if not os.path.isdir(top) or os.path.islink(top):
                _add(top, None)
                continue
            count = 0
            for folder, dirs, files in os.walk(top, followlinks=False):
                dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(folder, d))]
                for name in files:
                    if count >= _MAX_TREE_FILES:
                        return
                    _add(os.path.join(folder, name), None)
                    count += 1
        except Exception:  # noqa: BLE001 -- bookkeeping never breaks a write
            _log.debug("ide write ledger: a tree was not noted for %r", path, exc_info=True)


def remove(path) -> None:
    """``os.remove(path)`` as one noted IDE write (a restore deleting a file)."""
    with writing(path):
        os.remove(path)


def replace(src, dst) -> None:
    """``os.replace(src, dst)`` as one noted IDE write (an atomic save's last step)."""
    with writing(dst):
        os.replace(src, dst)


@contextlib.contextmanager
def writing(*paths):
    """Wrap one IDE write: a pending note before it and the state note after."""
    note_pending(paths)
    try:
        yield
    finally:
        note_writes(paths)


def since(start: float) -> list:
    """Every note taken at or after *start* (a ``mark``), oldest first."""
    with _lock:
        return [n for n in _notes if n[0] >= start]


def judge(notes: list, key: str, state: tuple) -> Optional[str]:
    """Who changed the file at *key* (a ``key_of`` spelling), now in *state*.

    ``"ide"`` -- the IDE left it exactly as it is now, or it is gone below a
    folder the IDE deleted, pasted over or renamed: not the command's change.
    ``"tree"`` -- it exists below such a folder but no note says the IDE left it
    so: the command may have changed it, so it is left out and named. ``"both"``
    -- the IDE wrote it in the window but it has changed since (or the write
    never finished): left out and named. ``None`` -- the IDE did not touch it."""
    touched = covered = False
    for _t, noted, noted_state in notes:
        if noted_state == TREE:
            if is_within_lexical(noted, key):   # both already resolved by key_of
                covered = True
            continue
        if noted != key:
            continue
        touched = True
        if noted_state == state:
            return "ide"
    if covered:
        return "ide" if state == GONE else "tree"
    return "both" if touched else None


# ---------------------------------------------------------------------------
# Recording windows: one per shell call, so two at once are known
# ---------------------------------------------------------------------------

@dataclasses.dataclass(eq=False)
class Window:
    """One shell call's recording window.

    ``chat`` and ``folder`` (the working folder, a ``key_of`` spelling; empty
    when it could not be resolved) say whose it is. Two clocks: ``start_mono`` /
    ``settled_mono`` (``time.monotonic_ns``) bound the window from its first look
    to the end of its second look and are the ONLY clock windows are compared on,
    so a wall-clock step cannot hide an overlap; ``start_ns`` / ``end_ns`` (wall
    clock, the clock a file's modified time is on) bound its command and are read
    only against file times. ``end_ns`` is None while the command runs,
    ``settled_mono`` None until the record is written; ``done`` then."""

    chat: str
    start_ns: int
    end_ns: Optional[int] = None
    done: bool = False
    folder: str = ""
    start_mono: int = 0
    settled_mono: Optional[int] = None


_windows: list = []


def _folder_key(folder) -> str:
    try:
        return key_of(folder) if folder else ""
    except Exception:  # noqa: BLE001 -- unresolvable: meets every window (fail closed)
        return ""


def open_window(owner, chat: str, folder=None) -> Window:
    """Open a window for *owner* (a recorder) on *folder*. Closed and done by
    ``close_window``, or, should the owner be dropped without it, when the owner
    is collected: a window left open would hold every later command's undo."""
    window = Window(chat=str(chat or ""), start_ns=time.time_ns(), folder=_folder_key(folder),
                    start_mono=time.monotonic_ns())
    with _lock:
        _prune_locked()
        _windows.append(window)
    weakref.finalize(owner, close_window, window, True)
    return window


def close_window(window: Window, done: bool = False) -> None:
    """The window's command has ended (``done``: and its record is written,
    which ends the window itself)."""
    with _lock:
        if window.end_ns is None:
            window.end_ns = time.time_ns()
        if done and window.settled_mono is None:
            window.settled_mono = time.monotonic_ns()
        window.done = window.done or done


def open_windows() -> list:
    """The windows whose command is still running."""
    with _lock:
        return [w for w in _windows if w.end_ns is None]


def _same_place(a: str, b: str) -> bool:
    """One folder contains the other (or either is unknown): their changes can meet."""
    return not a or not b or is_within_lexical(a, b) or is_within_lexical(b, a)


def overlapping(window: Window) -> list:
    """Every other window on a related folder whose time met *window*'s, open or
    settled. A window lasts until its second look ends, not its command: a
    command started during that look can change what the look reads."""
    now = time.monotonic_ns()
    end = window.settled_mono if window.settled_mono is not None else now
    with _lock:
        return [w for w in _windows if w is not window and w.start_mono <= end
                and (w.settled_mono if w.settled_mono is not None else now) >= window.start_mono
                and _same_place(w.folder, window.folder)]


def _prune_locked() -> None:
    """Drop the windows no record still to be written can meet."""
    live = [w.start_mono for w in _windows if not w.done]
    edge = min(live) if live else None
    _windows[:] = [w for w in _windows
                   if not w.done or (edge is not None and (w.settled_mono or 0) >= edge)]
