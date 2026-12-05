"""
tool_schema_cache.py — TTL-bounded cache for compiled tool JSON schemas.

On every dispatcher turn, schemas for all active tools are required.
Recompiling identical schemas on every turn wastes CPU and memory.
This module caches compiled schemas keyed by (tool_name, version) with:

    - TTL-based expiry using time.monotonic() (immune to NTP clock jumps)
    - Immutable MappingProxyType views returned to callers
    - Bounded capacity with oldest-entry eviction on overflow
    - Built-in hit/miss/eviction counters for observability
    - Thread-safe access via a single threading.Lock
"""

from __future__ import annotations

import dataclasses
import logging
import threading
import time
import types
from typing import Optional

__all__ = ["SchemaCacheEntry", "ToolSchemaCache"]

_log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# SchemaCacheEntry
# ---------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class SchemaCacheEntry:
    """Immutable record for a single cached schema.

    cached_at uses time.monotonic() so TTL arithmetic stays correct across
    NTP adjustments or manual system-clock changes — neither can cause a
    duration measurement to go negative or jump forward unexpectedly.
    """

    tool_name: str
    version: int
    schema: dict
    cached_at: float  # time.monotonic() snapshot at insertion


# ---------------------------------------------------------------------------
# ToolSchemaCache
# ---------------------------------------------------------------------------

class ToolSchemaCache:
    """Capacity-bounded, TTL-aware cache for tool JSON schemas.

    Public interface
    ----------------
    get(tool_name, version) -> dict | None
        Return an immutable MappingProxyType view of the cached schema, or
        None on miss / expiry.

    put(tool_name, version, schema) -> None
        Insert or refresh an entry. Evicts the oldest entry first when the
        cache would otherwise exceed max_entries.

    invalidate(tool_name) -> int
        Remove all version entries for tool_name. Returns count removed.

    invalidate_all() -> int
        Clear the entire cache. Returns prior entry count.

    evict_expired() -> int
        Remove all entries whose TTL has elapsed. Returns count removed.

    __len__() -> int
        Count of live (non-expired) entries.

    stats() -> dict
        Snapshot of size, hits, misses, evictions, max_entries, ttl_seconds.
    """

    def __init__(self, ttl_seconds: float = 300.0, max_entries: int = 256) -> None:
        if ttl_seconds <= 0:
            raise ValueError(f"ttl_seconds must be positive, got {ttl_seconds!r}")
        if max_entries < 1:
            raise ValueError(f"max_entries must be >= 1, got {max_entries!r}")

        self._ttl = ttl_seconds
        self._max = max_entries
        self._entries: dict[tuple[str, int], SchemaCacheEntry] = {}
        self._lock = threading.Lock()

        # Observability counters
        self._hits = 0
        self._misses = 0
        self._evictions = 0

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def get(self, tool_name: str, version: int) -> Optional[types.MappingProxyType]:
        """Return a read-only view of the schema, or None on miss/expiry."""
        key = (tool_name, version)
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                self._misses += 1
                _log.debug("cache miss: tool=%s version=%d", tool_name, version)
                return None

            if self._is_expired(entry):
                del self._entries[key]
                self._evictions += 1
                self._misses += 1
                _log.debug(
                    "cache expired-evict: tool=%s version=%d", tool_name, version
                )
                return None

            self._hits += 1
            _log.debug("cache hit: tool=%s version=%d", tool_name, version)
            return types.MappingProxyType(entry.schema)

    def put(self, tool_name: str, version: int, schema: dict) -> None:
        """Insert or refresh the schema for (tool_name, version).

        When inserting a brand-new key that would push the count past
        max_entries, the oldest entry (by cached_at) is evicted first.
        Refreshing an existing key never grows the count.
        """
        key = (tool_name, version)
        with self._lock:
            is_new_key = key not in self._entries
            if is_new_key and len(self._entries) >= self._max:
                self._evict_oldest_unsafe()

            entry = SchemaCacheEntry(
                tool_name=tool_name,
                version=version,
                schema=schema,
                cached_at=time.monotonic(),
            )
            self._entries[key] = entry
            _log.debug("cache put: tool=%s version=%d", tool_name, version)

    def invalidate(self, tool_name: str) -> int:
        """Remove all version entries for tool_name. Returns count removed."""
        with self._lock:
            targets = [k for k in self._entries if k[0] == tool_name]
            for k in targets:
                del self._entries[k]
            count = len(targets)
            if count:
                self._evictions += count
                _log.debug(
                    "cache invalidate: tool=%s removed=%d", tool_name, count
                )
            return count

    def invalidate_all(self) -> int:
        """Clear the cache entirely. Returns prior entry count."""
        with self._lock:
            count = len(self._entries)
            self._entries.clear()
            self._evictions += count
            _log.debug("cache invalidate_all: removed=%d", count)
            return count

    def evict_expired(self) -> int:
        """Remove all TTL-elapsed entries. Returns count removed."""
        with self._lock:
            return self._evict_expired_unsafe()

    def __len__(self) -> int:
        """Count of live (non-expired) entries."""
        with self._lock:
            self._evict_expired_unsafe()
            return len(self._entries)

    def stats(self) -> dict:
        """Atomic snapshot of cache metrics."""
        with self._lock:
            return {
                "size": len(self._entries),
                "hits": self._hits,
                "misses": self._misses,
                "evictions": self._evictions,
                "max_entries": self._max,
                "ttl_seconds": self._ttl,
            }

    # ------------------------------------------------------------------
    # Internal helpers (must be called under _lock)
    # ------------------------------------------------------------------

    def _is_expired(self, entry: SchemaCacheEntry) -> bool:
        return (time.monotonic() - entry.cached_at) >= self._ttl

    def _evict_expired_unsafe(self) -> int:
        """Scan and remove expired entries. Caller must hold _lock."""
        expired = [k for k, e in self._entries.items() if self._is_expired(e)]
        for k in expired:
            _log.debug(
                "cache ttl-evict: tool=%s version=%d", k[0], k[1]
            )
            del self._entries[k]
        if expired:
            self._evictions += len(expired)
        return len(expired)

    def _evict_oldest_unsafe(self) -> None:
        """Remove the single entry with the smallest cached_at. Caller holds _lock."""
        if not self._entries:
            return
        oldest_key = min(self._entries, key=lambda k: self._entries[k].cached_at)
        entry = self._entries.pop(oldest_key)
        self._evictions += 1
        _log.debug(
            "cache capacity-evict: tool=%s version=%d", entry.tool_name, entry.version
        )
