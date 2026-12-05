"""bg_spool.py -- a background run's output, on disk, bounded.

toolsfirst S3 (bgrun). Plan: docs/PLANS/ide-product/2026-12-02-toolsfirst-the-ides-tools-work-like-claude-codes.md
("S3 bgrun"). Guide: docs/Master-Project-Guide/rebuild/backend/bg-tasks.md.

A background run (a dev server, a watcher, a long build) can print for hours,
so its output goes to one file per task, never to memory, and the file keeps
only the first ``SPOOL_HEAD_BYTES`` and the last ``SPOOL_TAIL_BYTES`` of it --
the same head-and-tail rule as a foreground command (stoppable.py), with the
drop counted and said.

Every reader addresses the output by its byte offset in the WHOLE stream as
the command printed it (a cursor). The file maps that onto what it kept:

    header  ``HRSPOOL1 <head_len:12> <tail_start:16>\\n`` (fixed width)
    data    the first ``head_len`` bytes, then the bytes from ``tail_start`` on

Before anything is dropped, ``head_len`` and ``tail_start`` are 0 and the data
is the stream itself. A cursor inside the dropped middle reads from the next
kept byte and is told what was skipped. The file is rewritten whole (temp file,
atomic replace) only when the tail grows past twice its cap, so it never holds
more than head + 2 x tail.

Failures the spool absorbs, never the command: the disk full (the task runs
on; the output past that byte is said lost), the file deleted under it (reads
say the output is gone), a crash mid-write (a reader of a task that did not
end cleanly stops at the last whole line).
"""
from __future__ import annotations

import dataclasses
import logging
import os
import threading
from pathlib import Path
from typing import Optional

_log = logging.getLogger(__name__)

__all__ = ["SPOOL_HEAD_BYTES", "SPOOL_TAIL_BYTES", "Spool", "SpoolRead"]

#: The most of a background run's output kept from its start, and from its end.
SPOOL_HEAD_BYTES: int = 256 * 1024
SPOOL_TAIL_BYTES: int = 1024 * 1024
#: Past this many tails of untrimmed output after failed compactions, saving stops.
COMPACT_GIVE_UP: int = 6

_MAGIC = b"HRSPOOL1 "
_HEADER_LEN = len(_MAGIC) + 12 + 1 + 16 + 1


def _header(head_len: int, tail_start: int) -> bytes:
    return _MAGIC + b"%012d %016d\n" % (head_len, tail_start)


def _write_bytes(path: Path, data: bytes) -> None:
    """Append *data* to the existing file *path* (never creates it, so a file
    deleted under a running task stays deleted). The one write the disk-full
    case is tested through."""
    fd = os.open(str(path), os.O_WRONLY | os.O_APPEND | getattr(os, "O_BINARY", 0))
    try:
        view = memoryview(data)
        while view:
            n = os.write(fd, view)
            view = view[n:]
    finally:
        os.close(fd)


def _char_start(data: bytes, i: int) -> int:
    """The first index at or after *i* that does not split a UTF-8 character."""
    while i < len(data) and data[i] & 0xC0 == 0x80:
        i += 1
    return i


def _char_end(data: bytes) -> int:
    """The length of *data* without a UTF-8 character cut at its end."""
    n = len(data)
    for back in range(1, min(4, n) + 1):
        b = data[n - back]
        if b & 0xC0 == 0x80:
            continue
        need = 2 if 0xC0 <= b < 0xE0 else 3 if 0xE0 <= b < 0xF0 else 4 if b >= 0xF0 else 1
        return n - back if back < need else n
    return n


@dataclasses.dataclass
class SpoolRead:
    """One read: the text, where it began and where the next read begins."""

    text: str = ""
    start: int = 0
    next: int = 0
    skipped: Optional[tuple] = None     # (from, to): the dropped bytes the read jumped
    past_end: bool = False
    gone: bool = False
    lost_from: Optional[int] = None
    more: bool = False                  # kept output past ``next`` (read again)


class Spool:
    """One task's output file. Thread-safe; one writer (the task's readers)."""

    def __init__(self, path: Path, head_len: int, tail_start: int, data_len: int) -> None:
        self.path = Path(path)
        self.head_cap, self.tail_cap = SPOOL_HEAD_BYTES, SPOOL_TAIL_BYTES
        self._head_len, self._tail_start, self._data_len = head_len, tail_start, data_len
        self._lock = threading.Lock()
        self.lost_from: Optional[int] = None
        self.gone = False
        self._retry_at = 0                  # after a failed compaction: the size to retry at

    # ------------------------------------------------------------------ open
    @classmethod
    def create(cls, path) -> "Spool":
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_header(0, 0))
        return cls(path, 0, 0, 0)

    @classmethod
    def open(cls, path) -> "Spool":
        """An existing spool (after a restart); a missing or unreadable one
        reads as gone."""
        path = Path(path)
        try:
            with open(path, "rb") as fh:
                head = fh.read(_HEADER_LEN)
            size = path.stat().st_size
            if not head.startswith(_MAGIC) or len(head) != _HEADER_LEN:
                raise ValueError("not a spool")
            head_len, tail_start = int(head[9:21]), int(head[22:38])
        except (OSError, ValueError):
            spool = cls(path, 0, 0, 0)
            spool.gone = True
            return spool
        return cls(path, head_len, tail_start, size - _HEADER_LEN)

    # ------------------------------------------------------------------ facts
    @property
    def total(self) -> int:
        """Bytes the command printed (kept or dropped) up to the last write."""
        return self._tail_start + (self._data_len - self._head_len)

    @property
    def dropped(self) -> int:
        return max(0, self._tail_start - self._head_len)

    # ------------------------------------------------------------------ write
    def write(self, text: str) -> None:
        """Append *text*. Never raises: a full disk stops the saving (said by
        ``lost_from``), a deleted file stops it too (``gone``)."""
        if not text:
            return
        data = text.encode("utf-8", "replace")
        with self._lock:
            if self.gone or self.lost_from is not None:
                return
            try:
                _write_bytes(self.path, data)
            except FileNotFoundError:
                self.gone = True
                return
            except OSError:
                self.lost_from = self.total
                _log.warning("background output could not be saved to %s; the task runs on",
                             self.path.name, exc_info=True)
                return
            self._data_len += len(data)
            over = self._data_len - self._head_len
            if over > 2 * self.tail_cap and self.total > self.head_cap \
                    and self._data_len >= self._retry_at and not self._compact():
                self._compact_failed(over)

    def _compact_failed(self, over: int) -> None:
        """A compaction that failed (a file lock, a full disk): try again only
        after another ``tail_cap`` bytes, and past ``COMPACT_GIVE_UP`` tails
        stop saving and say so (``lost_from``) -- never one try per write, never
        a file that grows without end."""
        self._retry_at = self._data_len + self.tail_cap
        if over > COMPACT_GIVE_UP * self.tail_cap:
            self.lost_from = self.total
            _log.warning("background output %s could not be trimmed; saving stopped, the "
                         "task runs on", self.path.name)

    def _compact(self) -> bool:
        """Keep the head and the last ``tail_cap`` bytes; one atomic replace.
        False when it could not be done."""
        try:
            with open(self.path, "rb") as fh:
                fh.seek(_HEADER_LEN)
                data = fh.read()
        except OSError:
            return False
        head_len = self._head_len if self._head_len else min(self.head_cap, len(data))
        head = data[:head_len]
        cut = _char_start(data, max(head_len, len(data) - self.tail_cap))
        tail = data[cut:]
        tail_start = self.total - len(tail)
        tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            tmp.write_bytes(_header(head_len, tail_start) + head + tail)
            os.replace(tmp, self.path)
        except OSError:
            try:
                tmp.unlink()
            except OSError:
                pass
            return False
        self._head_len, self._tail_start = head_len, tail_start
        self._data_len = len(head) + len(tail)
        self._retry_at = 0
        return True

    # ------------------------------------------------------------------ read
    def _file_range(self, start: int, end: int) -> bytes:
        with open(self.path, "rb") as fh:
            fh.seek(_HEADER_LEN + start)
            return fh.read(max(0, end - start))

    def read(self, since: int, max_bytes: int, whole_lines: bool = False) -> SpoolRead:
        """Up to *max_bytes* of output from the cursor *since*. *whole_lines*:
        stop at the last whole line (a task that did not end cleanly)."""
        with self._lock:
            out = SpoolRead(lost_from=self.lost_from)
            total = self.total
            if self.gone or not self.path.exists():
                self.gone = True
                out.gone, out.start, out.next = True, min(max(0, since), total), total
                return out
            since = max(0, int(since))
            if since > total:
                out.past_end, since = True, total
            if self._head_len <= since < self._tail_start:
                out.skipped, since = (since, self._tail_start), self._tail_start
            data_len = self._data_len
            if since < self._head_len:
                pos, limit = since, min(self._head_len, since + max_bytes)
            else:
                pos = self._head_len + (since - self._tail_start)
                limit = min(data_len, pos + max_bytes)
            try:
                data = self._file_range(pos, limit)
            except OSError:
                out.gone, self.gone = True, True
                out.start, out.next = since, total
                return out
        skip = _char_start(data, 0) if since > 0 else 0
        end = _char_end(data)
        if whole_lines and pos + len(data) >= data_len:
            nl = data.rfind(b"\n", skip, end)
            end = nl + 1 if nl >= 0 else skip
        chunk = data[skip:end]
        out.start = since + skip
        out.next = out.start + len(chunk)
        out.text = chunk.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")
        out.more = out.next < total
        return out

    def last_lines(self, lines: int, max_chars: int, whole_lines: bool = False) -> str:
        """The last *lines* lines of what was kept, at most *max_chars*."""
        want = max(max_chars * 2, 8192)
        start = max(self._tail_start if self.dropped else 0, self.total - want)
        got = self.read(start, want + 1, whole_lines=whole_lines)
        text = got.text
        if got.start > 0 and "\n" in text:
            text = text.split("\n", 1)[1]                 # the first line is cut
        kept = text.rstrip("\n").split("\n")[-lines:] if text.strip() else []
        out = "\n".join(kept)
        return out[-max_chars:]

    def delete(self) -> None:
        with self._lock:
            self.gone = True
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                _log.warning("could not delete the spool %s", self.path.name, exc_info=True)
