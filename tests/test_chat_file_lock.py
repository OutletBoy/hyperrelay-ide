"""Tests for server.engine_rebuild.chat_file_lock.

Covers the public ``acquire`` helper across:
  - same chat-file path returns the same lock instance (identity);
  - distinct chat-file paths return distinct lock instances;
  - the lock is usable as a context manager;
  - mutual exclusion across two threads that contend for the same
    chat-file lock;
  - no deadlock when the same thread acquires-and-releases serially
    against the same path;
  - race-safe lazy initialization: many threads acquiring the same
    fresh chat-file path concurrently observe a single shared lock
    instance;
  - distinct chat-file locks do NOT serialize one another (parallel
    independent writes are not blocked).

Each test resets the module-level lock registry to keep state from
leaking across cases.
"""

from __future__ import annotations

import os
import threading
import time

import pytest

from server.engine_rebuild import chat_file_lock
from server.engine_rebuild.chat_file_lock import acquire


@pytest.fixture(autouse=True)
def _isolate_registry():
    """Clear the lock registry before AND after every test."""
    chat_file_lock._clear_locks()
    yield
    chat_file_lock._clear_locks()


# ---------------------------------------------------------------------------
# Identity and distinctness
# ---------------------------------------------------------------------------


def test_same_path_returns_same_lock_instance():
    """Two acquires against the same path produce the exact same Lock object."""
    lock_a = acquire("/tmp/chats/alpha.json")
    lock_b = acquire("/tmp/chats/alpha.json")
    assert lock_a is lock_b


def test_distinct_paths_return_distinct_lock_instances():
    """Each chat-file path gets its own Lock; locks are not shared across files."""
    lock_alpha = acquire("/tmp/chats/alpha.json")
    lock_beta = acquire("/tmp/chats/beta.json")
    assert lock_alpha is not lock_beta


def test_registry_size_grows_per_distinct_path():
    """The registry holds one entry per distinct chat-file argument."""
    assert chat_file_lock._registry_size() == 0
    acquire("/tmp/chats/one.json")
    assert chat_file_lock._registry_size() == 1
    acquire("/tmp/chats/one.json")  # Same path -- no new entry.
    assert chat_file_lock._registry_size() == 1
    acquire("/tmp/chats/two.json")
    assert chat_file_lock._registry_size() == 2


# ---------------------------------------------------------------------------
# Context-manager protocol
# ---------------------------------------------------------------------------


def test_lock_works_as_context_manager():
    """The returned lock supports ``with`` syntax (threading.Lock contract)."""
    chat_path = "/tmp/chats/ctxmgr.json"
    with acquire(chat_path):
        # Inside the critical section: simulate a short read-modify-write.
        time.sleep(0.001)
    # After the block exits the lock must be free; re-acquiring must succeed.
    with acquire(chat_path):
        pass


# ---------------------------------------------------------------------------
# Mutual exclusion
# ---------------------------------------------------------------------------


def test_mutual_exclusion_across_threads():
    """Two threads contending for the same lock never overlap their critical sections."""
    chat_path = "/tmp/chats/mutex.json"
    overlap_observed = threading.Event()
    inside_count = 0
    inside_lock = threading.Lock()

    def worker():
        nonlocal inside_count
        with acquire(chat_path):
            with inside_lock:
                inside_count += 1
                if inside_count > 1:
                    overlap_observed.set()
            # Hold the lock long enough that any race would have a chance
            # to surface; tens of milliseconds is plenty given Python's
            # thread switch granularity.
            time.sleep(0.05)
            with inside_lock:
                inside_count -= 1

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not overlap_observed.is_set(), \
        "Two threads were inside the chat_file_lock critical section simultaneously"
    assert inside_count == 0, "Counter did not balance to zero post-run"


def test_distinct_paths_run_in_parallel():
    """Locks for distinct chat files do not block one another."""
    inside_counts = {"alpha": 0, "beta": 0}
    overlap_observed = threading.Event()
    counter_lock = threading.Lock()

    def worker(path_key: str):
        with acquire(f"/tmp/chats/{path_key}.json"):
            with counter_lock:
                inside_counts[path_key] += 1
                # Overlap across paths is EXPECTED -- they must run
                # concurrently. We confirm at least one moment when both
                # paths are simultaneously inside their respective locks.
                if inside_counts["alpha"] >= 1 and inside_counts["beta"] >= 1:
                    overlap_observed.set()
            time.sleep(0.05)
            with counter_lock:
                inside_counts[path_key] -= 1

    threads = [
        threading.Thread(target=worker, args=("alpha",)),
        threading.Thread(target=worker, args=("beta",)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert overlap_observed.is_set(), \
        "Two distinct chat-file locks failed to run in parallel; they must not serialize each other"


# ---------------------------------------------------------------------------
# Same-thread serial reuse (no deadlock)
# ---------------------------------------------------------------------------


def test_same_thread_can_acquire_after_release():
    """A thread that releases and re-acquires the same lock does not deadlock."""
    chat_path = "/tmp/chats/serial.json"
    with acquire(chat_path):
        pass
    # Re-acquire from the same thread; would hang or fail if the prior
    # release leaked.
    acquired = acquire(chat_path).acquire(timeout=1.0)
    assert acquired, "Lock did not release after the with-block exited"
    acquire(chat_path).release()


# ---------------------------------------------------------------------------
# Race-safe lazy initialization
# ---------------------------------------------------------------------------


def test_concurrent_first_acquire_returns_single_instance():
    """Many threads racing to acquire the same fresh path observe one shared Lock."""
    chat_path = "/tmp/chats/race.json"
    instances: list[threading.Lock] = []
    instances_lock = threading.Lock()
    barrier = threading.Barrier(parties=8)

    def worker():
        # Synchronize every worker so they all hit ``acquire`` at the
        # same instant, maximizing the chance of catching a race in the
        # registry insertion.
        barrier.wait()
        lock_obj = acquire(chat_path)
        with instances_lock:
            instances.append(lock_obj)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(instances) == 8
    first = instances[0]
    assert all(inst is first for inst in instances), \
        "Concurrent first-acquire produced more than one Lock instance for the same path"
    # Registry holds exactly one entry for the contended path.
    assert chat_file_lock._registry_size() == 1


# ---------------------------------------------------------------------------
# Diagnostic helpers
# ---------------------------------------------------------------------------


def test_clear_locks_empties_the_registry():
    """``_clear_locks`` drops every registered entry; subsequent acquires get fresh locks."""
    first = acquire("/tmp/chats/clearme.json")
    chat_file_lock._clear_locks()
    assert chat_file_lock._registry_size() == 0
    second = acquire("/tmp/chats/clearme.json")
    assert second is not first, \
        "Post-clear acquire returned the previously-cleared lock; expected a fresh instance"


# ---------------------------------------------------------------------------
# Path canonicalization (Sprint 12 Wave 1A Task 4c bundled P1)
# ---------------------------------------------------------------------------


def test_path_canonicalization_returns_same_lock(tmp_path):
    """Differently-shaped paths to the same file collapse to one shared lock.

    Bundled defense-in-depth from the Task 1A-4b CQ review: prior contract
    required callers to canonicalize, but a stray ``./`` segment or a
    relative path silently produced a distinct lock and broke the
    serialization guarantee. ``os.path.realpath`` inside ``acquire``
    collapses every alias to a single registry key.
    """
    target = tmp_path / "subdir" / "chat.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("[]", encoding="utf-8")

    # Three differently-shaped paths to the SAME underlying file:
    #   - the absolute path as-is,
    #   - the same path with a ``./`` segment that realpath normalizes,
    #   - the same path expressed via the parent + the leaf joined back.
    abs_form = str(target)
    dotted_form = str(target.parent / "." / target.name)
    rejoined_form = os.path.join(str(target.parent), target.name)

    lock_a = acquire(abs_form)
    lock_b = acquire(dotted_form)
    lock_c = acquire(rejoined_form)

    assert lock_a is lock_b, \
        "Same file via ``./`` segment did not share a lock with the absolute form"
    assert lock_a is lock_c, \
        "Same file via os.path.join did not share a lock with the absolute form"
    # Registry holds exactly one entry: the realpath-canonical form.
    assert chat_file_lock._registry_size() == 1
