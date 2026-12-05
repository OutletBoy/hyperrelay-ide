"""Rebuild Engine -- in-memory per-(key, model) quota pacer (modeldefaults-c1, Q3).

Plan: docs/PLANS/ide-product/2026-11-22-modeldefaults-settings-hold-each-seats-defaults-the-chat-overrides.md
(Revision 2026-11-23 19:43, Q3).

Remembers, in memory only, the per-minute cap and per-day exhaustion time that
Google quota 429 refusals named for a ``(key_hash, model_id)`` pair:

* Keys are held ONLY as one-way SHA-256 hashes in memory -- never stored raw,
  never written to disk, never logged, never placed in an event.
* An unrefused key has no entry and is never paced.
* The 60-second minute window is measured on the monotonic clock so wall-clock
  steps backwards never stretch or break a wait.
* A cap of 0 blocks immediately with zero-limit words and never divides.
* A per-day exhaustion blocks with Q1's day words until midnight Pacific time,
  then clears automatically when the wall clock passes the reset.
* A server restart forgets all state; the first refusal after a restart teaches
  the pacer again.
"""
from __future__ import annotations

import hashlib
import math
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from server.engine_rebuild.vertex_url import bare_model_id

MINUTE_WINDOW_S: float = 60.0
_EPSILON_S: float = 1e-9


@dataclass(frozen=True)
class PaceDecision:
    """What ``QuotaPacer.claim_slot`` decides before a send.

    ``action`` is ``"send"``, ``"wait"`` (sleep ``wait_s`` and re-check, showing
    ``message``) or ``"block"`` (do not call the provider; yield ``message``).
    """

    action: str
    wait_s: float = 0.0
    message: str = ""


@dataclass
class _Bucket:
    minute_cap: int | None = None
    sends: list[float] = field(default_factory=list)
    model_display: str = ""
    day_until: float | None = None
    day_message: str = ""


def _key_hash(api_key: str) -> str:
    """One-way hash of an API key for in-memory keying only."""
    return hashlib.sha256(api_key.encode("utf-8", errors="surrogatepass")).hexdigest()


def _bucket_key(api_key: str, model_id: str) -> tuple[str, str]:
    return (_key_hash(api_key), bare_model_id(model_id or "").lower())


def pacing_words(cap: int, model_display: str, wait_s: float) -> str:
    """Plain words shown while pacing under Google's per-minute cap."""
    noun = "request" if cap == 1 else "requests"
    for_model = f" for {model_display}" if model_display else ""
    secs = max(1, int(math.ceil(wait_s))) if wait_s > 0 else 0
    return f"Pacing to Google's {cap} {noun} a minute{for_model}; sending in {secs} s."


def _zero_limit_words(model_display: str) -> str:
    what = model_display or "This model"
    return (
        f"Google allows no requests for {what} -- its quota limit: 0. "
        "Waiting will not help; raise the quota or use another key."
    )


class QuotaPacer:
    """Thread-safe in-memory pacer keyed by one-way ``(sha256(key), model)``."""

    def __init__(
        self,
        mono_clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self._mono = mono_clock
        self._wall = wall_clock
        self._lock = threading.Lock()
        self._buckets: dict[tuple[str, str], _Bucket] = {}

    def __repr__(self) -> str:
        # Never includes any key material.
        with self._lock:
            count = len(self._buckets)
        return f"QuotaPacer(buckets={count})"

    def wall_now(self) -> float:
        return float(self._wall())

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()

    def _prune(self, bucket: _Bucket, mono_now: float) -> None:
        cutoff = mono_now - MINUTE_WINDOW_S + _EPSILON_S
        if bucket.sends:
            bucket.sends = [ts for ts in bucket.sends if ts > cutoff]

    def claim_slot(self, api_key: str, model_id: str) -> PaceDecision:
        """Atomically check cap/day-block and claim a send slot if under cap."""
        if not api_key:
            return PaceDecision("send")
        key = _bucket_key(api_key, model_id)
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                return PaceDecision("send")
            if bucket.minute_cap == 0:
                return PaceDecision("block", message=_zero_limit_words(bucket.model_display))
            if bucket.day_until is not None:
                if float(self._wall()) < bucket.day_until:
                    return PaceDecision("block", message=bucket.day_message)
                bucket.day_until = None
                bucket.day_message = ""
            cap = bucket.minute_cap
            if cap is None:
                return PaceDecision("send")
            if cap <= 0:
                return PaceDecision("block", message=_zero_limit_words(bucket.model_display))
            mono_now = float(self._mono())
            self._prune(bucket, mono_now)
            if len(bucket.sends) < cap:
                bucket.sends.append(mono_now)
                return PaceDecision("send")
            wait_s = max(0.0, (bucket.sends[0] + MINUTE_WINDOW_S) - mono_now)
            return PaceDecision(
                "wait",
                wait_s=wait_s,
                message=pacing_words(cap, bucket.model_display, wait_s),
            )

    def record_send(self, api_key: str, model_id: str) -> None:
        """Record a retry send in an already-learned minute bucket."""
        if not api_key:
            return
        key = _bucket_key(api_key, model_id)
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None or not bucket.minute_cap or bucket.minute_cap <= 0:
                return
            mono_now = float(self._mono())
            self._prune(bucket, mono_now)
            bucket.sends.append(mono_now)

    def learn_minute_cap(
        self,
        api_key: str,
        model_id: str,
        cap: int,
        model_display: str = "",
    ) -> None:
        """Teach the per-minute cap Google named on a 429 refusal."""
        if not api_key or isinstance(cap, bool):
            return
        key = _bucket_key(api_key, model_id)
        with self._lock:
            bucket = self._buckets.setdefault(key, _Bucket())
            if model_display:
                bucket.model_display = model_display
            if cap <= 0:
                bucket.minute_cap = 0
                return
            bucket.minute_cap = int(cap)

    def learn_day_exhausted(
        self,
        api_key: str,
        model_id: str,
        until: float,
        message: str,
    ) -> None:
        """Teach that today's per-day allowance is used until ``until`` (epoch s)."""
        if not api_key:
            return
        key = _bucket_key(api_key, model_id)
        with self._lock:
            bucket = self._buckets.setdefault(key, _Bucket())
            bucket.day_until = float(until)
            bucket.day_message = message


_DEFAULT_PACER = QuotaPacer()


def default_pacer() -> QuotaPacer:
    return _DEFAULT_PACER


def reset_default_pacer() -> None:
    _DEFAULT_PACER.reset()
