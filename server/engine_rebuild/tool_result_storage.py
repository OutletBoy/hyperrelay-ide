"""
tool_result_storage.py -- Large-result offload system for HyperRelay's tool pipeline.

When a tool's output exceeds the in-memory threshold (BaseTool.max_result_chars = 50 000
characters), the full content is written to disk and the conversation history holds only a
StoredResultRef descriptor. This keeps per-session memory bounded so long agentic sessions
do not exhaust heap under sustained tool activity.

Advancement over a naive global-lock implementation:
  - Per-session locks: concurrent stores across different sessions parallelize freely.
  - Atomic write (tmp + os.replace): readers never observe partial content on disk-full
    or abrupt process termination.
  - ID sanitization raises rather than strips: silent stripping can map two distinct IDs to
    the same sanitized form, causing cross-session file collisions and data leaks.
  - Session lock entries are removed on cleanup_session_results: bounds dict memory growth
    in deployments that cycle through many short-lived sessions.
  - A short HANDLE per stored result ("r1", "r2", ... unique in its session; resultorder
    O4): plain text every model can name, kept on disk beside the body so it survives a
    restart, claimed by an exclusive link so two stores at once never share one. A handle
    is read only through its grammar (``normalize_handle``), never used as a path.
  - A ceiling on one stored body (result_show.STORE_CEILING): past it the first and the
    last half are kept around one marker line, and the ref counts what was dropped.
"""

from __future__ import annotations

import dataclasses
import logging
import os
import re
import tempfile
import threading
from pathlib import Path

from server.engine_rebuild.result_show import cap_for_store

__all__ = ["StoredResultRef", "ToolResultStorage", "normalize_handle"]

_log = logging.getLogger(__name__)

# Identifiers must consist solely of characters safe for use as path components.
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")

# A handle: "r" and a number from 1, no leading zero, at most nine digits.
_HANDLE_RE = re.compile(r"r[1-9][0-9]{0,8}")
_HANDLE_FILE_RE = re.compile(r"r([1-9][0-9]{0,8})\.handle")


def normalize_handle(raw: str) -> str | None:
    """The handle *raw* spells ("R1", " r1 " -> "r1"), or None when it is not
    one ("r01", "r0", "../r1", "r1\\x00", ...). The only door from model text
    to a handle file: what passes is "r" and ASCII digits, never a path."""
    if not isinstance(raw, str):
        return None
    text = raw.strip().lower()
    return text if _HANDLE_RE.fullmatch(text) else None


def _claim(path: Path, text: str) -> bool:
    """Create *path* holding *text*, only if it does not exist yet: False when
    another store got there first. The file appears whole (an exclusive hard
    link of a finished temp file), so a reader never sees it half-written."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    try:
        os.link(tmp, path)
        return True
    except FileExistsError:
        return False
    except OSError:  # a filesystem with no hard links: an exclusive create
        try:
            with open(path, "x", encoding="utf-8") as fh:
                fh.write(text)
            return True
        except FileExistsError:
            return False
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def _sanitize_id(raw: str) -> str:
    """Validate *raw* as a storage-safe identifier and return it unchanged.

    Raises ValueError when *raw* is empty or contains any character outside
    [A-Za-z0-9_-].  Raising (rather than silently stripping) prevents two
    distinct caller-supplied identifiers from collapsing to the same sanitized
    form and causing a cross-session file collision.
    """
    if not raw or not _SAFE_ID_RE.match(raw):
        raise ValueError(f"invalid id: {raw!r}")
    return raw


# ---------------------------------------------------------------------------
# StoredResultRef
# ---------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class StoredResultRef:
    """Lightweight descriptor held in conversation history in place of full content.

    Immutable so it can be safely passed across agent boundaries without
    defensive copying.
    """

    session_id: str
    tool_use_id: str
    file_path: Path
    char_count: int          # the stored body's length
    handle: str = ""         # "r1": the name the model reads and fetches by
    dropped_chars: int = 0   # > 0: over the ceiling, this much of the middle was not kept


# ---------------------------------------------------------------------------
# ToolResultStorage
# ---------------------------------------------------------------------------

class ToolResultStorage:
    """Disk-backed store for large tool results with per-session concurrency isolation.

    Storage layout on disk::

        <storage_root>/
            <sanitized_session_id>/
                <sanitized_tool_use_id>.txt       -- committed result
                <sanitized_tool_use_id>.txt.tmp   -- transient during atomic write only
                <sanitized_tool_use_id>.hid       -- its handle ("r3")
                r<N>.handle                       -- handle r<N>: holds its tool_use_id

    The .tmp file exists only while a write is in flight; it is atomically
    replaced with the final file by os.replace before the session lock is released.
    A handle file is created exclusively, so the next free number is decided on
    disk -- the same across store instances (one is made per request) and restarts.
    """

    def __init__(self, storage_root: str | Path | None = None) -> None:
        """Initialise the storage manager.

        Args:
            storage_root: Absolute path for the backing directory tree.  When
                omitted, defaults to ``<system-temp>/hyperrelay_tool_results``.
                Created on construction (idempotent).
        """
        if storage_root is None:
            self._root = Path(tempfile.gettempdir()) / "hyperrelay_tool_results"
        else:
            self._root = Path(storage_root)
        self._root.mkdir(parents=True, exist_ok=True)

        self._session_locks: dict[str, threading.Lock] = {}
        # Guards mutations to _session_locks itself; never held while a
        # per-session lock is also held.
        self._dict_lock = threading.Lock()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get_session_lock(self, sanitized_session: str) -> threading.Lock:
        """Return the per-session lock, creating it on first access.

        Uses double-checked locking so the common case (session already known)
        avoids acquiring _dict_lock entirely.  _dict_lock is always released
        before the caller acquires the returned session lock, so the two locks
        are never held concurrently.
        """
        lock = self._session_locks.get(sanitized_session)
        if lock is not None:
            return lock
        with self._dict_lock:
            lock = self._session_locks.get(sanitized_session)
            if lock is None:
                lock = threading.Lock()
                self._session_locks[sanitized_session] = lock
        return lock

    def _session_dir(self, sanitized_session: str) -> Path:
        return self._root / sanitized_session

    def _debug_session_count(self) -> int:
        """Return the number of tracked session lock entries (test introspection only)."""
        return len(self._session_locks)

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def store_result(
        self,
        session_id: str,
        tool_use_id: str,
        content: str,
    ) -> StoredResultRef:
        """Write *content* to disk atomically and return a reference descriptor.

        The write sequence is:
            1. Write to ``<tool_use_id>.txt.tmp`` inside the session directory.
            2. Call ``os.replace`` to move it to ``<tool_use_id>.txt``.

        Both steps occur while holding the per-session lock, so concurrent calls
        for the same session are fully serialized without blocking other sessions.

        Args:
            session_id:   Caller-supplied session identifier ([A-Za-z0-9_-] only).
            tool_use_id:  Caller-supplied tool-use identifier ([A-Za-z0-9_-] only).
            content:      Full text content to persist.

        Returns:
            StoredResultRef pointing at the committed file.

        Raises:
            ValueError: If either identifier contains disallowed characters or is empty.
        """
        s_session = _sanitize_id(session_id)
        s_tool_use = _sanitize_id(tool_use_id)

        session_dir = self._session_dir(s_session)
        session_dir.mkdir(parents=True, exist_ok=True)

        target_path = session_dir / f"{s_tool_use}.txt"
        tmp_path = session_dir / f"{s_tool_use}.txt.tmp"

        body, dropped = cap_for_store(content)
        session_lock = self._get_session_lock(s_session)
        with session_lock:
            tmp_path.write_text(body, encoding="utf-8")
            os.replace(tmp_path, target_path)
            handle = self._handle_for(session_dir, s_tool_use)

        ref = StoredResultRef(
            session_id=s_session,
            tool_use_id=s_tool_use,
            file_path=target_path,
            char_count=len(body),
            handle=handle,
            dropped_chars=dropped,
        )
        _log.debug(
            "tool_result_storage: stored — session=%s tool_use=%s chars=%d",
            s_session,
            s_tool_use,
            ref.char_count,
        )
        return ref

    def load_result(self, ref: StoredResultRef) -> str:
        """Read and return the content described by *ref*.

        Raises:
            FileNotFoundError: If the backing file has been evicted by a
                cleanup call.
        """
        return ref.file_path.read_text(encoding="utf-8")

    def load_by_ids(self, session_id: str, tool_use_id: str) -> str | None:
        """Load a stored result by its identifiers; None when absent.

        The read-side companion to store_result for callers that hold only
        the (session_id, tool_use_id) pair rather than a StoredResultRef --
        the on-disk key is deterministic, so the path reconstructs directly.
        No session lock is needed on the read path: a tool_use_id's result is
        write-once at offload time and only read afterwards (the fetch happens
        on a LATER turn than the store), and the write itself lands via
        os.replace -- so a reader observes either the complete prior file or
        the complete new one, never a torn write, and never races the replace
        of its own id. Invalid identifiers return None (the sanitizer's
        refusal doubles as the absent case for lookups).
        """
        try:
            s_session = _sanitize_id(session_id)
            s_tool_use = _sanitize_id(tool_use_id)
        except ValueError:
            return None
        path = self._session_dir(s_session) / f"{s_tool_use}.txt"
        try:
            return path.read_text(encoding="utf-8")
        except (FileNotFoundError, IsADirectoryError, OSError):
            return None

    def _handle_for(self, session_dir: Path, s_tool_use: str) -> str:
        """The handle of *s_tool_use* in *session_dir*: its existing one, or the
        next free number, claimed on disk (called under the session lock)."""
        known = self._read(session_dir / f"{s_tool_use}.hid")
        if known is not None and normalize_handle(known) == known:
            return known
        numbers = []
        for entry in os.scandir(session_dir):
            match = _HANDLE_FILE_RE.fullmatch(entry.name)
            if match:
                numbers.append(int(match.group(1)))
        number = max(numbers, default=0) + 1
        while not _claim(session_dir / f"r{number}.handle", s_tool_use):
            number += 1                       # another store took it a moment ago
        handle = f"r{number}"
        tmp = session_dir / f"{s_tool_use}.hid.tmp"
        tmp.write_text(handle, encoding="utf-8")
        os.replace(tmp, session_dir / f"{s_tool_use}.hid")
        return handle

    @staticmethod
    def _read(path: Path) -> str | None:
        try:
            return path.read_text(encoding="utf-8")
        except (FileNotFoundError, IsADirectoryError, OSError, UnicodeDecodeError):
            return None

    def load_by_handle(self, session_id: str, handle: str) -> str | None:
        """The body stored under *handle* in *session_id*; None when absent or
        when *handle* is not a handle (it never becomes a path)."""
        found = self.load_by_key(session_id, handle, ids=False)
        return found[1] if found is not None else None

    def load_by_key(self, session_id: str, key: str, ids: bool = True):
        """(handle, body) for *key* in *session_id* -- a handle first, then (when
        *ids*) a tool_use_id; None when nothing is stored under it. The handle
        is "" for a body stored before handles existed."""
        try:
            s_session = _sanitize_id(session_id)
        except ValueError:
            return None
        session_dir = self._session_dir(s_session)
        handle = normalize_handle(key)
        if handle is not None:
            owner = self._read(session_dir / f"{handle}.handle")
            if owner is not None and _SAFE_ID_RE.match(owner):
                body = self.load_by_ids(s_session, owner)
                if body is not None:
                    return handle, body
        if not ids or not isinstance(key, str):
            return None
        tool_use_id = key.strip()
        body = self.load_by_ids(s_session, tool_use_id)
        if body is None:
            return None
        known = self._read(session_dir / f"{tool_use_id}.hid")
        return (known if known and normalize_handle(known) == known else ""), body

    def has_result(self, ref: StoredResultRef) -> bool:
        """Return True when the backing file for *ref* is present on disk."""
        return ref.file_path.is_file()

    def cleanup_session_results(self, session_id: str) -> int:
        """Delete every stored result for *session_id* and remove its directory.

        Returns the count of files deleted.  Returns 0 silently when the
        session directory does not exist.  After cleanup the per-session lock
        entry is removed from the internal dict to prevent unbounded growth in
        long-running deployments.

        Raises:
            ValueError: If *session_id* contains disallowed characters or is empty.
        """
        s_session = _sanitize_id(session_id)
        session_dir = self._session_dir(s_session)

        if not session_dir.is_dir():
            return 0

        session_lock = self._get_session_lock(s_session)
        deleted = 0
        with session_lock:
            for item in list(session_dir.iterdir()):
                if item.is_file():
                    item.unlink()
                    deleted += 1
            session_dir.rmdir()

        # Remove the lock entry after releasing it -- _dict_lock and the session
        # lock must never be held simultaneously, so this goes outside the block.
        with self._dict_lock:
            self._session_locks.pop(s_session, None)

        _log.debug(
            "tool_result_storage: cleaned session — session=%s deleted=%d",
            s_session,
            deleted,
        )
        return deleted

    def cleanup_all(self) -> int:
        """Delete every stored result across all sessions.

        Returns the total file count deleted.  Operates under the assumption
        of exclusive maintenance access -- per-session locks are not acquired,
        but _dict_lock is held while clearing the session lock registry.

        Returns:
            Total number of individual result files removed.
        """
        total = 0
        for entry in list(self._root.iterdir()):
            if entry.is_dir():
                for item in list(entry.iterdir()):
                    if item.is_file():
                        item.unlink()
                        total += 1
                entry.rmdir()

        with self._dict_lock:
            self._session_locks.clear()

        return total
