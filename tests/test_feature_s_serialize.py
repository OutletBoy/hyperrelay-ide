"""
Feature S: Async Serialization Queue — Tests

Tests for:
- S-T01: Two writes to same skill serialized (async)
- S-T02: Different skills proceed in parallel (async)
- S-T03: Timeout raises SkillLockTimeout (sync)
- S-T04: Sync variant serializes correctly

All tests are self-contained — no network, no filesystem.
"""

import asyncio
import os
import sys
import threading
import time
import unittest

# Ensure project root is on sys.path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from server.engine.skill_serialize import (
    SkillLockTimeout,
    serialize_by_key,
    serialize_by_key_sync,
    _reset_all_locks,
    DEFAULT_LOCK_TIMEOUT_SECONDS,
)


# ════════════════════════════════════════════════════════════════
# HELPERS
# ════════════════════════════════════════════════════════════════

def _run_async(coro):
    """Run an async coroutine in a fresh event loop."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# ════════════════════════════════════════════════════════════════
# S-T01: TWO WRITES TO SAME SKILL SERIALIZED (ASYNC)
# ════════════════════════════════════════════════════════════════

class TestAsyncSameKeySerialized(unittest.TestCase):
    """Two concurrent operations on the same skill_key must run sequentially."""

    def setUp(self):
        _reset_all_locks()

    def tearDown(self):
        _reset_all_locks()

    def test_same_key_serialized(self):
        """Operations on the same key should not overlap in time."""
        execution_log = []

        async def operation(op_id, skill_key, duration):
            async with serialize_by_key(skill_key, timeout=10.0):
                execution_log.append(f"{op_id}_start")
                await asyncio.sleep(duration)
                execution_log.append(f"{op_id}_end")

        async def run():
            # Both operations target the same key "github"
            await asyncio.gather(
                operation("A", "github", 0.1),
                operation("B", "github", 0.1),
            )

        _run_async(run())

        # One must complete before the other starts
        # Valid orderings: [A_start, A_end, B_start, B_end] or [B_start, B_end, A_start, A_end]
        self.assertEqual(len(execution_log), 4)
        # The second start must come after the first end
        first_end_idx = next(i for i, e in enumerate(execution_log) if e.endswith("_end"))
        second_start_idx = next(
            i for i, e in enumerate(execution_log)
            if e.endswith("_start") and i > 0
        )
        self.assertGreaterEqual(
            second_start_idx, first_end_idx,
            f"Operations overlapped: {execution_log}"
        )


# ════════════════════════════════════════════════════════════════
# S-T02: DIFFERENT SKILLS PROCEED IN PARALLEL (ASYNC)
# ════════════════════════════════════════════════════════════════

class TestAsyncDifferentKeysParallel(unittest.TestCase):
    """Operations on different skill_keys should run in parallel."""

    def setUp(self):
        _reset_all_locks()

    def tearDown(self):
        _reset_all_locks()

    def test_different_keys_parallel(self):
        """Operations on 'github' and 'docker' should overlap in time."""
        timestamps = {}

        async def operation(skill_key, duration):
            async with serialize_by_key(skill_key, timeout=10.0):
                timestamps[f"{skill_key}_start"] = time.monotonic()
                await asyncio.sleep(duration)
                timestamps[f"{skill_key}_end"] = time.monotonic()

        async def run():
            await asyncio.gather(
                operation("github", 0.15),
                operation("docker", 0.15),
            )

        _run_async(run())

        # Both should have started before either ended (parallel execution)
        github_start = timestamps["github_start"]
        docker_start = timestamps["docker_start"]
        github_end = timestamps["github_end"]
        docker_end = timestamps["docker_end"]

        # The later start should be before the earlier end (overlap)
        later_start = max(github_start, docker_start)
        earlier_end = min(github_end, docker_end)
        self.assertLess(
            later_start, earlier_end,
            f"Operations did not run in parallel: github={github_start:.3f}-{github_end:.3f}, "
            f"docker={docker_start:.3f}-{docker_end:.3f}"
        )


# ════════════════════════════════════════════════════════════════
# S-T03: TIMEOUT RAISES SkillLockTimeout (SYNC)
# ════════════════════════════════════════════════════════════════

class TestSyncTimeout(unittest.TestCase):
    """Sync variant should raise SkillLockTimeout when lock can't be acquired."""

    def setUp(self):
        _reset_all_locks()

    def tearDown(self):
        _reset_all_locks()

    def test_timeout_raises_skill_lock_timeout(self):
        """If the lock is held, a second caller should timeout."""
        lock_acquired = threading.Event()
        holder_can_release = threading.Event()
        timeout_raised = [False]
        error_msg = [None]

        def holder():
            with serialize_by_key_sync("github", timeout=10.0):
                lock_acquired.set()
                holder_can_release.wait(timeout=5.0)

        def waiter():
            lock_acquired.wait(timeout=5.0)
            try:
                with serialize_by_key_sync("github", timeout=0.2):
                    pass  # Should never reach here
            except SkillLockTimeout as e:
                timeout_raised[0] = True
                error_msg[0] = str(e)

        t_holder = threading.Thread(target=holder, daemon=True)
        t_waiter = threading.Thread(target=waiter, daemon=True)

        t_holder.start()
        t_waiter.start()
        t_waiter.join(timeout=5.0)

        # Let the holder release
        holder_can_release.set()
        t_holder.join(timeout=5.0)

        self.assertTrue(timeout_raised[0], "SkillLockTimeout was not raised")
        self.assertIn("github", error_msg[0])
        self.assertIn("0.2", error_msg[0])

    def test_skill_lock_timeout_attributes(self):
        """SkillLockTimeout should carry skill_key and timeout."""
        e = SkillLockTimeout("docker", 5.0)
        self.assertEqual(e.skill_key, "docker")
        self.assertEqual(e.timeout, 5.0)
        self.assertIn("docker", str(e))
        self.assertIn("5.0", str(e))


# ════════════════════════════════════════════════════════════════
# S-T04: SYNC VARIANT SERIALIZES CORRECTLY
# ════════════════════════════════════════════════════════════════

class TestSyncSerialization(unittest.TestCase):
    """Sync serialize_by_key_sync should prevent concurrent mutations."""

    def setUp(self):
        _reset_all_locks()

    def tearDown(self):
        _reset_all_locks()

    def test_sync_same_key_serialized(self):
        """Two threads writing to the same key should not overlap."""
        shared_counter = [0]
        max_concurrent = [0]
        lock_for_counter = threading.Lock()

        def increment_operation():
            with serialize_by_key_sync("github", timeout=10.0):
                with lock_for_counter:
                    shared_counter[0] += 1
                    current = shared_counter[0]
                    if current > max_concurrent[0]:
                        max_concurrent[0] = current

                time.sleep(0.05)

                with lock_for_counter:
                    shared_counter[0] -= 1

        threads = [threading.Thread(target=increment_operation, daemon=True) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10.0)

        # Max concurrent should be exactly 1 (serialized)
        self.assertEqual(max_concurrent[0], 1, "Operations were not serialized")

    def test_sync_different_keys_not_blocked(self):
        """Different keys should not block each other."""
        timestamps = {}
        ts_lock = threading.Lock()

        def operation(skill_key, duration):
            with serialize_by_key_sync(skill_key, timeout=10.0):
                with ts_lock:
                    timestamps[f"{skill_key}_start"] = time.monotonic()
                time.sleep(duration)
                with ts_lock:
                    timestamps[f"{skill_key}_end"] = time.monotonic()

        t1 = threading.Thread(target=operation, args=("alpha", 0.15), daemon=True)
        t2 = threading.Thread(target=operation, args=("beta", 0.15), daemon=True)
        t1.start()
        t2.start()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)

        # Both should overlap (parallel)
        later_start = max(timestamps["alpha_start"], timestamps["beta_start"])
        earlier_end = min(timestamps["alpha_end"], timestamps["beta_end"])
        self.assertLess(later_start, earlier_end, "Different keys did not run in parallel")


# ════════════════════════════════════════════════════════════════
# ADDITIONAL: DEFAULT CONSTANT
# ════════════════════════════════════════════════════════════════

class TestConstants(unittest.TestCase):
    """Verify module constants."""

    def test_default_timeout(self):
        self.assertEqual(DEFAULT_LOCK_TIMEOUT_SECONDS, 30.0)


if __name__ == '__main__':
    unittest.main()
