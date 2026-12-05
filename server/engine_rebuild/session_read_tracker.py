"""
session_read_tracker.py -- Process-scoped record of what the AI saw of each file, per session.

The Rebuild engine constructs a fresh ToolContext on every assistant turn, so a
per-context set would forget a read at the turn boundary. This module keeps one
process-level store keyed on session_id, so a file read on turn N still counts
on turn N+1.

readfresh (2026-11-19): a read records a FINGERPRINT of the file -- its
modification time, size and the sha256 of its bytes -- not just its path. A
write, edit or delete asks ``check_fresh`` first; a file changed on disk since
the read (the person's own editor, a second device, a sync tool) answers
``changed`` and the tool refuses with "read it again". The AI's own staged
change is accepted too (``record_change``), so its second edit in one reply,
and its next reply after the change lands, are not refused. The hash decides;
a same-size, same fine-grained-time file only skips the hash.

fix round 1 (R1): the state the AI read is accepted only while its own change
is PENDING -- still held, unwritten, by the staging area that staged it (that
area is the caller's current one and is not sealed). Once the area commits or
rolls back, only the AI's own state is accepted, so a card revert, an editor
undo to the read state, a reverted create or a reverted delete is "changed".
A rolled-back change cannot be told from a revert: it asks for a read (the
safe side; a read costs one call). R3: a read made while the change is pending
that sees the old state keeps the change. R2: ``forget_call`` drops the read a
given tool call recorded (the turn budget refused to show it).

Paths are keyed by ``path_key``: absolute, ``..`` collapsed, one slash style
and, on Windows, case-folded -- so ``README.md``, ``readme.md`` and
``src/../README.md`` are one file there.

Public surface
--------------
Fingerprint, fingerprint_file(path), path_key(path)
SessionReadTracker
    .record_read(session_id, path, fingerprint=None) -- the AI saw this file now
    .record_change(session_id, path, data, area=None) -- the AI staged these bytes
    .check_fresh(session_id, path, area=None) -> "fresh" | "changed" | "gone" | "never-read"
    .forget_call(session_id, call_key) -> bool        -- drop the read that call made
    .forget(session_id, path) / .has_read(session_id, path)
    .forget_change(session_id, path)                 -- the commit left the AI's change unwritten
    .session_paths(session_id) / .reset_session(session_id)
get_default_tracker() -> SessionReadTracker
freshness(reads, path, area=None) / note_read(reads, path, fp)
note_change(reads, path, data, area=None) / note_unwritten(reads, path)
    Helpers the file tools call on ``ctx.recently_read_paths``; a plain set
    (test doubles) falls back to membership.

_SessionReadProxy (module-private) pairs a tracker with a session_id and keeps
the set-like interface (.add, __contains__, __len__) ToolContext callers use;
__len__ counts only paths added through this proxy, so a fresh ToolContext
reports len() == 0.
"""

from __future__ import annotations

import hashlib
import os
import threading
import weakref
from collections import OrderedDict
from dataclasses import dataclass
from typing import Final, Optional

__all__ = [
    "Fingerprint",
    "SessionReadTracker",
    "fingerprint_file",
    "freshness",
    "get_default_tracker",
    "note_change",
    "note_missing",
    "note_read",
    "note_unwritten",
    "path_key",
    "stale_refusal",
]

FRESH: Final = "fresh"
CHANGED: Final = "changed"
GONE: Final = "gone"
NEVER_READ: Final = "never-read"

_HASH_CHUNK: Final = 1 << 20
# Reads remembered per session by the tool call that made them (R2: the turn
# budget may refuse a read later in the same turn). A turn is far smaller.
_CALL_MEMORY: Final = 512


@dataclass(frozen=True)
class Fingerprint:
    """What a file was: ``exists`` False means the file was not there."""

    exists: bool
    size: int = 0
    sha256: str = ""
    mtime_ns: int = 0  # 0 = unknown (a staged change not yet on disk)


ABSENT: Final = Fingerprint(exists=False)


def path_key(path: str) -> str:
    """One key per file: absolute, ``..`` collapsed, one slash style, case-folded on Windows."""
    return os.path.normcase(os.path.abspath(str(path)))


def fingerprint_bytes(data: Optional[bytes]) -> Fingerprint:
    """The fingerprint of *data* (None = the file will not exist)."""
    if data is None:
        return ABSENT
    return Fingerprint(True, len(data), hashlib.sha256(data).hexdigest())


def fingerprint_file(path: str) -> Fingerprint:
    """Stat and hash *path* now, streaming (a symlink is followed to its target).

    A missing file is ``ABSENT``. A file that changes while it is hashed
    (time or size moved) raises OSError so nothing torn is recorded.
    """
    try:
        with open(path, "rb") as fh:
            before = os.fstat(fh.fileno())
            digest = hashlib.sha256()
            for block in iter(lambda: fh.read(_HASH_CHUNK), b""):
                digest.update(block)
            after = os.fstat(fh.fileno())
    except FileNotFoundError:
        return ABSENT
    if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
        raise OSError(f"{path} changed while it was being read")
    return Fingerprint(True, before.st_size, digest.hexdigest(), before.st_mtime_ns)


def _matches(recorded: Fingerprint, path: str, st: Optional[os.stat_result], cache: dict) -> bool:
    """True when the file at *path* (stat *st*, None = missing) is *recorded*."""
    if not recorded.exists or st is None:
        return not recorded.exists and st is None
    if st.st_size != recorded.size:
        return False
    # The time only saves a hash: same size and the same FINE-grained time
    # (a whole-second time may be a coarse network drive -- hash it).
    if recorded.mtime_ns and st.st_mtime_ns == recorded.mtime_ns and st.st_mtime_ns % 1_000_000_000:
        return True
    if "sha" not in cache:
        try:
            cache["sha"] = fingerprint_file(path).sha256
        except OSError:  # changing as we hash it, or unreadable: not a match
            cache["sha"] = ""
    return cache["sha"] == recorded.sha256


def _same_state(a: Fingerprint, b: Fingerprint) -> bool:
    """True when *a* and *b* are the same content (the time is not compared)."""
    return (a.exists, a.size, a.sha256) == (b.exists, b.size, b.sha256)


def _current_call_key() -> Optional[str]:
    """The key of the tool call running here (its tool_use_id), or None outside one.

    Every dispatch runs in its own egress call scope, a context variable a
    worker thread inherits, so a parallel read sees its own call.
    """
    try:
        from server.engine_rebuild.confinement.egress import current_call
        scope = current_call()
    except Exception:  # pragma: no cover - a broken import never blocks a read
        return None
    key = getattr(scope, "key", None)
    return key if isinstance(key, str) and key else None


class _Entry:
    """Per file: the spelling last used, the state the AI saw (base), its own
    staged state, and the staging area holding that change (a weak reference)."""

    __slots__ = ("spelled", "base", "own", "area")

    def __init__(self, spelled: str, base: Fingerprint) -> None:
        self.spelled = spelled
        self.base = base
        self.own: Optional[Fingerprint] = None
        self.area: Optional[weakref.ReferenceType] = None

    def pending(self, current_area: object = None) -> bool:
        """True while the own change is still held, unwritten, by its staging area.

        That area must be alive and unsealed and -- when the caller names its
        current area -- that very area: an area a failed reply left behind is
        never pending for the next reply.
        """
        if self.own is None or self.area is None:
            return False
        area = self.area()
        if area is None or (current_area is not None and area is not current_area):
            return False
        is_sealed = getattr(area, "is_sealed", None)
        try:
            return callable(is_sealed) and not is_sealed()
        except Exception:
            return False


class SessionReadTracker:
    """Thread-safe, process-scoped store of read fingerprints per session.

    One Lock guards the inner dict (INV-6: parallel file_read calls record
    from worker threads). Disk I/O (stat, hash) runs outside the lock.
    """

    def __init__(self) -> None:
        self._lock: Final[threading.Lock] = threading.Lock()
        self._store: dict[str, dict[str, _Entry]] = {}
        # session -> {tool call key: (path key, the entry that call recorded)}
        self._calls: dict[str, OrderedDict] = {}

    def record_read(
        self, session_id: str, absolute_path: str, fingerprint: Optional[Fingerprint] = None
    ) -> None:
        """Record that the AI saw *absolute_path* as *fingerprint* (default: as it is on disk now).

        The newest read wins and forgets any earlier own change -- except a
        change still pending whose old state is what this read saw (R3: the
        disk does not hold the staged change yet). Idempotent for an
        unchanged file. The read is remembered by the tool call that made it
        (``forget_call``).
        """
        if fingerprint is None:
            try:
                fingerprint = fingerprint_file(absolute_path)
            except OSError:
                fingerprint = ABSENT
        key = path_key(absolute_path)
        call = _current_call_key()
        entry = _Entry(str(absolute_path), fingerprint)
        with self._lock:
            bucket = self._store.setdefault(session_id, {})
            old = bucket.get(key)
            if old is not None and old.pending() and _same_state(old.base, fingerprint):
                entry.own, entry.area = old.own, old.area
            bucket[key] = entry
            if call is not None:
                calls = self._calls.setdefault(session_id, OrderedDict())
                calls[call] = (key, entry)
                calls.move_to_end(call)
                while len(calls) > _CALL_MEMORY:
                    calls.popitem(last=False)

    def forget_call(self, session_id: str, call_key: str) -> bool:
        """Drop the read tool call *call_key* recorded, while it is still the newest for its file.

        The turn budget calls this when it refuses to show that read (R2): a
        read the AI never saw does not count. True when the call recorded a
        read (a newer read of the same file, made by another call, stays).
        """
        with self._lock:
            found = self._calls.get(session_id, {}).pop(call_key, None)
            if found is None:
                return False
            key, entry = found
            bucket = self._store.get(session_id, {})
            if bucket.get(key) is entry:
                del bucket[key]
            return True

    def record_change(
        self, session_id: str, absolute_path: str, data: Optional[bytes], area: object = None
    ) -> None:
        """Record that the AI staged *data* (None = a delete) for *absolute_path* in *area*.

        The state the AI saw stays accepted only while *area* holds the
        change unwritten (the same reply's next edit); once the area commits,
        only the staged state is accepted. A file the AI never read is
        recorded as absent before it.
        """
        own = fingerprint_bytes(data)
        key = path_key(absolute_path)
        try:
            ref = weakref.ref(area) if area is not None else None
        except TypeError:  # cannot be weakly referenced: never pending (the strict side)
            ref = None
        with self._lock:
            bucket = self._store.setdefault(session_id, {})
            entry = bucket.get(key)
            if entry is None:
                entry = bucket[key] = _Entry(str(absolute_path), ABSENT)
            entry.own, entry.area = own, ref

    def check_fresh(self, session_id: str, absolute_path: str, area: object = None) -> str:
        """``fresh`` / ``changed`` / ``gone`` / ``never-read`` for the file on disk now.

        *area* is the caller's current staging area. The state the AI read is
        accepted only when it has no own change on record or that change is
        still pending in *area*; after it landed, only the own state is.
        """
        key = path_key(absolute_path)
        with self._lock:
            entry = self._store.get(session_id, {}).get(key)
            if entry is None:
                return NEVER_READ
            base, own = entry.base, entry.own
            base_ok = own is None or entry.pending(area)
        try:
            st: Optional[os.stat_result] = os.stat(absolute_path)
        except FileNotFoundError:
            st = None
        except OSError:  # cannot even stat it: never vouch for it
            return CHANGED
        cache: dict = {}
        if base_ok and _matches(base, absolute_path, st, cache):
            return FRESH
        if own is not None and _matches(own, absolute_path, st, cache):
            # The AI's own change landed: it is what the AI knows now.
            landed = own if st is None else Fingerprint(True, own.size, own.sha256, st.st_mtime_ns)
            with self._lock:
                current = self._store.get(session_id, {}).get(key)
                if current is entry and entry.own is own:
                    entry.base, entry.own, entry.area = landed, None, None
            return FRESH
        known = base if base_ok or own is None else own
        if st is None and known.exists and base.exists:
            # Deleted since: a file the AI created and the person removed
            # (base absent) is a plain "changed".
            return GONE
        return CHANGED

    def forget_change(self, session_id: str, absolute_path: str) -> None:
        """Forget the AI's own change to *absolute_path*: the commit left it unwritten.

        commitfresh C3: the person saved the file while the change was staged,
        so the change never reached the disk. Only the state the AI read stays,
        and that is not the disk now, so the next change needs a read.
        """
        with self._lock:
            entry = self._store.get(session_id, {}).get(path_key(absolute_path))
            if entry is not None:
                entry.own, entry.area = None, None

    def forget(self, session_id: str, absolute_path: str) -> None:
        """Drop what was recorded for *absolute_path* (a read found it missing)."""
        with self._lock:
            self._store.get(session_id, {}).pop(path_key(absolute_path), None)

    def has_read(self, session_id: str, absolute_path: str) -> bool:
        """Return True when *absolute_path* (any spelling of it) was recorded for *session_id*."""
        with self._lock:
            return path_key(absolute_path) in self._store.get(session_id, {})

    def session_paths(self, session_id: str) -> set[str]:
        """A snapshot of the recorded paths for *session_id*, as last spelled."""
        with self._lock:
            return {e.spelled for e in self._store.get(session_id, {}).values()}

    def reset_session(self, session_id: str) -> None:
        """Discard everything recorded for *session_id*; other sessions untouched."""
        with self._lock:
            self._store.pop(session_id, None)
            self._calls.pop(session_id, None)


# ---------------------------------------------------------------------------
# Module-level default instance
# ---------------------------------------------------------------------------

_default_tracker: Final[SessionReadTracker] = SessionReadTracker()


def get_default_tracker() -> SessionReadTracker:
    """Return the module-level shared tracker (ToolContext.__post_init__ wires it)."""
    return _default_tracker


# ---------------------------------------------------------------------------
# Helpers the file tools call on ctx.recently_read_paths
# ---------------------------------------------------------------------------

def freshness(reads: object, path: str, area: object = None) -> str:
    """The freshness of *path* through *reads* (a proxy, or a plain set in test doubles).

    *area* is the caller's current staging area (``check_fresh``).
    """
    check = getattr(reads, "check_fresh", None)
    if callable(check):
        return check(path, area)
    try:
        return FRESH if path in reads else NEVER_READ  # type: ignore[operator]
    except TypeError:
        return NEVER_READ


def stale_refusal(action: str, path: str, state: str) -> Optional[str]:
    """The words a write, edit or delete refuses with when *state* is stale; None otherwise."""
    if state == CHANGED:
        return f"{action} blocked: {path!r} changed since you read it -- read it again before changing it."
    if state == GONE:
        return f"{action} blocked: {path!r} was deleted since you read it -- read it again before changing it."
    return None


def note_read(reads: object, path: str, fingerprint: Optional[Fingerprint]) -> None:
    """Record a read of *path* seen as *fingerprint* through *reads*."""
    record = getattr(reads, "record", None)
    if callable(record):
        record(path, fingerprint)
    else:
        reads.add(path)  # type: ignore[attr-defined]


def note_missing(reads: object, path: str) -> None:
    """A read found *path* missing: forget the earlier read, so writing it is a plain create."""
    forget = getattr(reads, "forget", None)
    if callable(forget):
        forget(path)


def note_unwritten(reads: object, path: str) -> None:
    """The commit left the AI's change to *path* unwritten: forget it (a plain set: nothing)."""
    forget_change = getattr(reads, "forget_change", None)
    if callable(forget_change):
        forget_change(path)


def note_change(reads: object, path: str, data: object, area: object = None) -> None:
    """Record the AI's own bytes for *path* (None = deleted), staged in *area*.

    Values other than bytes or None are ignored.
    """
    record = getattr(reads, "record_change", None)
    if callable(record) and (data is None or isinstance(data, bytes)):
        record(path, data, area)


# ---------------------------------------------------------------------------
# _SessionReadProxy (module-private)
# ---------------------------------------------------------------------------

class _SessionReadProxy:
    """Adapter that exposes a set-like interface over a (tracker, session_id) pair.

        ctx.recently_read_paths.add(path)        # records the file as it is now
        path in ctx.recently_read_paths           # queries the full session scope
        len(ctx.recently_read_paths)              # paths added via THIS proxy only
    """

    __slots__ = ("_tracker", "_session_id", "_local_paths")

    def __init__(self, tracker: SessionReadTracker, session_id: str) -> None:
        self._tracker: SessionReadTracker = tracker
        self._session_id: str = session_id
        self._local_paths: set[str] = set()

    def add(self, path: str) -> None:
        """Record *path* as it is on disk now, in the tracker and the local set."""
        self.record(path, None)

    def record(self, path: str, fingerprint: Optional[Fingerprint]) -> None:
        """Record *path* seen as *fingerprint* (None = as it is on disk now)."""
        self._tracker.record_read(self._session_id, path, fingerprint)
        # GIL-atomic set.add; a free-threading (nogil) build needs a lock here.
        self._local_paths.add(path)

    def record_change(self, path: str, data: Optional[bytes], area: object = None) -> None:
        self._tracker.record_change(self._session_id, path, data, area)

    def check_fresh(self, path: str, area: object = None) -> str:
        return self._tracker.check_fresh(self._session_id, path, area)

    def forget(self, path: str) -> None:
        self._tracker.forget(self._session_id, path)

    def forget_change(self, path: str) -> None:
        self._tracker.forget_change(self._session_id, path)

    def __contains__(self, path: object) -> bool:
        """Return True when *path* was recorded for this session (any prior turn)."""
        if not isinstance(path, str):
            return False
        return self._tracker.has_read(self._session_id, path)

    def __len__(self) -> int:
        """Count of paths added through this proxy instance only."""
        return len(self._local_paths)

    def __repr__(self) -> str:  # pragma: no cover
        return (
            f"_SessionReadProxy(session_id={self._session_id!r}, "
            f"local={self._local_paths!r})"
        )
