"""Per-chat-file in-process mutex for the Rebuild engine.

Serializes read-modify-write cycles against a single chat JSON file so
two concurrent writers (e.g., a streaming-response persister and a
mid-stream revert truncation) cannot race on the file's atomic-rename
tail and lose one another's append.

The module exposes a single helper, ``acquire(chat_file)``, which returns
a ``threading.Lock`` instance dedicated to the supplied chat file path.
Callers use it as a context manager:

    from server.engine_rebuild.chat_file_lock import acquire

    with acquire(str(chat_path)):
        # read chat -> mutate -> atomic-rename write
        ...

Locks are lazy-instantiated per chat-file path on first acquire, stored
in a module-level dict, and reused for every subsequent call against the
same path. A meta-lock guards the registry mutation itself so two threads
that race to acquire the lock for a brand-new chat file always observe
the same lock instance (CPython's ``dict.setdefault`` is atomic under
the GIL but the meta-lock makes the contract explicit and portable).

Scope:
  - In-process. Two HyperRelay processes opening the same chat directory
    are NOT serialized by this module; the deployment model is
    single-process so this is moot in practice.
  - Per chat-file path. Distinct paths receive distinct locks; concurrent
    writes against different chat files run in parallel.
  - NOT reentrant. A call site that re-enters the same lock from the
    same thread will deadlock; this is intentional -- reentrancy here
    would mask a design defect (the higher-layer orchestration should
    never need to re-acquire its own write lock).

Sealing v1: registry growth is unbounded across the process lifetime
(one entry per chat file ever touched). The sweep policy lives at the
caller -- chat directories are gitignored ephemeral runtime data; a
process restart drops the registry. A pruning helper can be added if
long-lived deployments accumulate enough entries to matter.
"""

from __future__ import annotations

import os
import threading


# Module-level registry: one threading.Lock per chat-file path.
# Module-private; external callers go through ``acquire``.
_LOCKS: dict[str, threading.Lock] = {}

# Meta-lock guarding mutation of ``_LOCKS``. Acquired only for the brief
# window during which a new entry is being inserted. The chat-file lock
# itself is never held while the meta-lock is held, so deadlock-by-
# ordering is structurally impossible.
_REGISTRY_LOCK = threading.Lock()


def acquire(chat_file: str) -> threading.Lock:
    """Return the ``threading.Lock`` associated with ``chat_file``.

    First-call paths lazy-instantiate the lock under the meta-lock so
    two threads racing to acquire the same fresh chat-file lock observe
    a single shared instance.

    The returned object is the lock itself, not a context manager
    wrapper. Python's ``threading.Lock`` already implements the context-
    manager protocol, so the caller writes::

        with acquire(chat_path):
            ...

    Parameters
    ----------
    chat_file:
        Path to the chat JSON file. Callers MAY pass any path
        representation (absolute, relative, with ``./``, or a symlink
        alias); the helper normalizes the input via
        ``os.path.realpath`` so every alias for the same underlying
        file produces the same lock instance. This is defense-in-depth
        against accidental caller drift -- prior contract required
        callers to canonicalize themselves, and silent lock divergence
        on a stray relative path was the failure mode this collapses.

    Returns
    -------
    threading.Lock
        The lock dedicated to ``chat_file``. Same call with any alias
        of the same underlying file always returns the same instance
        for the lifetime of the process.
    """
    # Canonicalize first so symlinks, ``./`` segments, and relative
    # vs absolute representations all collapse to a single registry
    # key. Prior contract pushed canonicalization onto the caller; this
    # collapses the silent lock-divergence failure mode by construction.
    chat_file = os.path.realpath(chat_file)

    # Fast path: lock already exists. Plain dict reads are atomic under
    # CPython's GIL, so we can probe without taking the meta-lock for
    # the common case (every call after the first against a given path).
    lock = _LOCKS.get(chat_file)
    if lock is not None:
        return lock

    # Slow path: first-call instantiation. The meta-lock serializes the
    # check-and-set so two threads racing to create the lock for the
    # same chat file end up sharing one instance.
    with _REGISTRY_LOCK:
        # Double-check under the meta-lock: another thread may have
        # populated the entry between our get() above and our acquire()
        # of the meta-lock.
        lock = _LOCKS.get(chat_file)
        if lock is None:
            lock = threading.Lock()
            _LOCKS[chat_file] = lock
    return lock


# ---------------------------------------------------------------------------
# Diagnostic helpers (test fixtures and introspection only).
# ---------------------------------------------------------------------------


def _clear_locks() -> None:
    """Drop every registered lock. Test fixtures use this for isolation.

    Acquires the meta-lock so a clear during a concurrent ``acquire``
    cannot interleave with the registry insertion. Any chat-file lock
    that was already handed out remains valid in the holding caller's
    scope; only the registry mapping is cleared. Subsequent
    ``acquire(same_path)`` calls receive a fresh lock instance.
    """
    with _REGISTRY_LOCK:
        _LOCKS.clear()


def _registry_size() -> int:
    """Return the current count of registered chat-file locks."""
    return len(_LOCKS)
