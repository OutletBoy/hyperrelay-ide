"""
Feature S: Async Serialization Queue

Per-key async and sync lock wrappers that prevent concurrent skill operations
(install, write, delete) on the same skill from corrupting state.

Different skills can operate in parallel. Same skill → serialized.
Timeout raises SkillLockTimeout after 30 seconds.

All functions are pure — no global singletons, no class state.
"""

import asyncio
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from typing import Dict


# ════════════════════════════════════════════════════════════════
# CONSTANTS
# ════════════════════════════════════════════════════════════════

DEFAULT_LOCK_TIMEOUT_SECONDS = 30.0


# ════════════════════════════════════════════════════════════════
# EXCEPTIONS
# ════════════════════════════════════════════════════════════════

class SkillLockTimeout(Exception):
    """Raised when a per-skill lock cannot be acquired within the timeout."""

    def __init__(self, skill_key: str, timeout: float):
        self.skill_key = skill_key
        self.timeout = timeout
        super().__init__(
            f"Could not acquire lock for skill '{skill_key}' "
            f"within {timeout:.1f}s — another operation is in progress"
        )


# ════════════════════════════════════════════════════════════════
# ASYNC VARIANT
# ════════════════════════════════════════════════════════════════

# Module-level lock registries. Each maps skill_key → Lock.
# Registries are lazily populated and cleaned up is deferred
# (lock objects are lightweight — no need for eager cleanup).
_async_locks: Dict[str, asyncio.Lock] = {}
_async_registry_lock = asyncio.Lock()


def _get_async_lock(key: str) -> asyncio.Lock:
    """Get or create an asyncio.Lock for the given skill key.

    NOT threadsafe — must be called inside _async_registry_lock.
    """
    if key not in _async_locks:
        _async_locks[key] = asyncio.Lock()
    return _async_locks[key]


@asynccontextmanager
async def serialize_by_key(
    skill_key: str,
    timeout: float = DEFAULT_LOCK_TIMEOUT_SECONDS,
):
    """Async context manager that serializes operations on the same skill_key.

    Usage:
        async with serialize_by_key("github"):
            await install_skill("github")

    Different keys can proceed in parallel. Same key → queued.
    Raises SkillLockTimeout if the lock isn't acquired within `timeout` seconds.
    """
    # Get or create the per-key lock (registry access is itself serialized)
    async with _async_registry_lock:
        lock = _get_async_lock(skill_key)

    # Acquire the per-key lock with timeout
    try:
        acquired = await asyncio.wait_for(lock.acquire(), timeout=timeout)
    except asyncio.TimeoutError:
        raise SkillLockTimeout(skill_key, timeout)

    if not acquired:
        raise SkillLockTimeout(skill_key, timeout)

    try:
        yield
    finally:
        lock.release()


# ════════════════════════════════════════════════════════════════
# SYNC VARIANT
# ════════════════════════════════════════════════════════════════

_sync_locks: Dict[str, threading.Lock] = {}
_sync_registry_lock = threading.Lock()


def _get_sync_lock(key: str) -> threading.Lock:
    """Get or create a threading.Lock for the given skill key.

    NOT threadsafe — must be called inside _sync_registry_lock.
    """
    if key not in _sync_locks:
        _sync_locks[key] = threading.Lock()
    return _sync_locks[key]


@contextmanager
def serialize_by_key_sync(
    skill_key: str,
    timeout: float = DEFAULT_LOCK_TIMEOUT_SECONDS,
):
    """Sync context manager that serializes operations on the same skill_key.

    Usage:
        with serialize_by_key_sync("github"):
            install_skill_sync("github")

    Different keys can proceed in parallel. Same key → queued.
    Raises SkillLockTimeout if the lock isn't acquired within `timeout` seconds.
    """
    with _sync_registry_lock:
        lock = _get_sync_lock(skill_key)

    acquired = lock.acquire(timeout=timeout)
    if not acquired:
        raise SkillLockTimeout(skill_key, timeout)

    try:
        yield
    finally:
        lock.release()


# ════════════════════════════════════════════════════════════════
# TEST UTILITIES (not for production use)
# ════════════════════════════════════════════════════════════════

def _reset_all_locks():
    """Reset all lock registries. For testing only."""
    global _async_locks, _sync_locks
    _async_locks = {}
    _sync_locks = {}
