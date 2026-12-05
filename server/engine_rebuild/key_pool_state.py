"""Rebuild Engine -- which key of a pool to send with, and which keys rest.
===========================================================================
keypool-a1 (plan: docs/PLANS/ide-seats-in-the-loop/2026-10-27-keypool-a-the-
pool-and-its-rotation-in-the-engine.md, decisions 4, 5 and 10, fold 10; the
rules are brief points 21, 33, 35 (a) and 37-40).

THE RULES, per pool:

* **One key until a limit** (33): the pool keeps sending with its CURRENT key
  -- one per pool, not per chat (decision 4: a provider cache belongs to one
  key's project). When that key hits a key-specific limit
  (``key_pool_errors``) the next ready key in the person's order takes over
  at once (21); the order wraps, so the pool laps forever (35 (a)).
* **A failed key rests** until the wait the provider named (Retry-After),
  and never less than a lap floor (``LAP_FLOOR_S``: 15 s, then 45 s), so the
  third try lands a minute after the first and a per-minute window has turned
  over. A request is never sent to a key inside its wait.
* **Three failing laps in a row put the key on the hour wait** (37): any
  key-specific failure counts (a rate limit one lap and a quota the next still
  count, or a reply could lap forever -- decision 10); a good answer resets the
  count to zero. When the hour is up the key gets one try: a good answer puts
  it back in the lap, a failure puts it straight back on the hour. A wait the
  provider named of an hour or more is the hour wait too.
* **The pool pauses only when EVERY key is on the hour wait** (38, 39):
  until then ``pick`` answers ``Waiting`` with the next try's time; then
  ``Paused`` with each key's reason and the first key's return time.
* **A key that cannot reach a model** (Google's free tier at ``limit: 0``)
  is skipped for that model for an hour, and still serves the others (brief
  point 32); it does not count toward the hour wait.
* **Two chats on one pool** share this state (``state_for``); two requests
  that failed on one key in the same lap count once (``started_at``).

THE FILE (decision 5): ``relay/key_pool_state.json`` -- never ``roster.json``,
which is reloaded and rewritten whole on every save. It holds member
fingerprints and times, never a key. Writes are atomic (a temporary file and
``os.replace``) under a lock; the file is re-read when another process changed
it; a write that fails is logged and the state in memory still holds, so a
full disk never sends a request inside a wait. Times are wall-clock: after a
sleep the waits are re-checked against the clock, and a clock set backwards
never stretches a wait past its own length. A broken file starts clean.

The loop's own Vertex wait rule (``tools/cc-relay/lib/key_rotation.py``: a 429
waits, then the same key) is a different rule set and is never merged with
this one (brief point 21).
"""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from server.engine_rebuild.key_pool_errors import (
    CANNOT_REACH_MODEL, CREDIT, MAX_RETRY_AFTER_S, NOT_KEY_SPECIFIC, QUOTA, RATE, REFUSED,
)

_log = logging.getLogger(__name__)

HOUR_S = 3600.0
LAPS_TO_HOUR = 3
LAP_FLOOR_S = (15.0, 45.0)        # the rest after the 1st and the 2nd failing lap
STATE_FILE = "key_pool_state.json"
_KEY_KINDS = frozenset({RATE, QUOTA, CREDIT, REFUSED, CANNOT_REACH_MODEL})


# ---------------------------------------------------------------------------
# What pick answers
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Ready:
    """Send with ``member_id``. ``started_at`` goes back with a failure."""
    member_id: str
    started_at: float = field(default=0.0, compare=False)


@dataclass(frozen=True)
class Waiting:
    """No key is ready yet, but not every key is on the hour wait."""
    next_try_at: float

    def next_try_s(self, now: float) -> float:
        return max(0.0, self.next_try_at - now)


@dataclass(frozen=True)
class KeyReason:
    member_id: str
    kind: str
    back_at: float
    streak: int


@dataclass(frozen=True)
class Paused:
    """Every key is on the hour wait (or cannot reach this model)."""
    reasons: tuple[KeyReason, ...]
    first_back_at: Optional[float]


# ---------------------------------------------------------------------------
# Reading the file safely
# ---------------------------------------------------------------------------

def _num(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    value = float(value)
    return value if math.isfinite(value) else default


def _wait_record(raw: Any) -> Dict[str, float]:
    raw = raw if isinstance(raw, dict) else {}
    return {"not_before": max(0.0, _num(raw.get("not_before"))), "set_at": _num(raw.get("set_at")),
            "wait_s": min(max(0.0, _num(raw.get("wait_s"))), MAX_RETRY_AFTER_S)}


def _fresh_entry() -> Dict[str, Any]:
    return {"kind": "", "streak": 0, "not_before": 0.0, "set_at": 0.0, "wait_s": 0.0,
            "hour_wait": False, "last_failed_at": 0.0, "models": {}}


def _clean_entry(raw: Any) -> Dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    entry = _fresh_entry()
    entry.update(_wait_record(raw))
    kind = raw.get("kind")
    entry["kind"] = kind if kind in _KEY_KINDS else ""
    streak = raw.get("streak")
    entry["streak"] = streak if isinstance(streak, int) and not isinstance(streak, bool) and streak > 0 else 0
    entry["hour_wait"] = raw.get("hour_wait") is True
    entry["last_failed_at"] = _num(raw.get("last_failed_at"))
    models = raw.get("models") if isinstance(raw.get("models"), dict) else {}
    entry["models"] = {m: _wait_record(w) for m, w in models.items() if isinstance(m, str)}
    return entry


def _clean_pool(raw: Any) -> Dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    keys = raw.get("keys") if isinstance(raw.get("keys"), dict) else {}
    current = raw.get("current")
    return {"current": current if isinstance(current, str) else None,
            "current_failed": raw.get("current_failed") is True,
            "keys": {k: _clean_entry(v) for k, v in keys.items() if isinstance(k, str)}}


def _clean_state(raw: Any) -> Dict[str, Any]:
    pools = raw.get("pools") if isinstance(raw, dict) else None
    pools = pools if isinstance(pools, dict) else {}
    return {"version": 1, "pools": {p: _clean_pool(v) for p, v in pools.items() if isinstance(p, str)}}


def _retry_after(value: Any) -> Optional[float]:
    seconds = _num(value, -1.0)
    return min(seconds, MAX_RETRY_AFTER_S) if seconds >= 0 else None


def _rebase(record: Dict[str, Any], now: float) -> bool:
    """A clock set backwards: the wait restarts from now, never longer."""
    if record["not_before"] > 0 and now < record["set_at"]:
        record["set_at"] = now
        record["not_before"] = min(record["not_before"], now + record["wait_s"])
        return True
    return False


# ---------------------------------------------------------------------------
# The state
# ---------------------------------------------------------------------------

class KeyPoolState:
    """Every pool's key state, in one file in ``relay_dir``. Use
    ``state_for`` so every chat in this process shares one instance."""

    def __init__(self, relay_dir: str, clock: Callable[[], float] = time.time) -> None:
        self.path = os.path.join(relay_dir, STATE_FILE)
        self._clock = clock
        self._lock = threading.RLock()
        self._sig: Any = None
        self._data: Dict[str, Any] = _clean_state(None)

    # -- the file ---------------------------------------------------------

    def _signature(self) -> Any:
        try:
            st = os.stat(self.path)
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size)

    def _reload(self) -> None:
        """Re-read the file when it changed since this process last read or
        wrote it (another process wrote it, or this is the first use)."""
        sig = self._signature()
        if sig == self._sig:
            return
        self._sig = sig
        if sig is None:
            return                     # no file (yet, or removed): memory holds
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                self._data = _clean_state(json.load(handle))
        except (OSError, ValueError, RecursionError):
            _log.warning("key pool state: %s is unreadable; starting clean", self.path)
            self._data = _clean_state(None)

    def _write(self) -> None:
        tmp = "%s.%d.%d.tmp" % (self.path, os.getpid(), threading.get_ident())
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(self._data, handle, sort_keys=True)
            os.replace(tmp, self.path)
            self._sig = self._signature()
        except OSError:
            _log.warning("key pool state: could not write %s; kept in memory", self.path, exc_info=True)
            try:
                os.remove(tmp)
            except OSError:
                pass

    def _pool(self, pool_id: str) -> Dict[str, Any]:
        return self._data["pools"].setdefault(str(pool_id), _clean_pool(None))

    # -- reading one key ----------------------------------------------------

    @staticmethod
    def _model_wait(entry: Optional[Dict[str, Any]], model: str) -> Optional[Dict[str, float]]:
        if not entry or not model:
            return None
        return entry["models"].get(model)

    def _back_at(self, entry: Optional[Dict[str, Any]], model: str) -> float:
        if not entry:
            return 0.0
        skip = self._model_wait(entry, model)
        return max(entry["not_before"], skip["not_before"] if skip else 0.0)

    def _long_wait(self, entry: Optional[Dict[str, Any]], model: str, now: float) -> bool:
        if not entry:
            return False
        skip = self._model_wait(entry, model)
        if skip and skip["not_before"] > now:
            return True
        return entry["hour_wait"] and entry["not_before"] > now

    def _tidy(self, pool: Dict[str, Any], ids: List[str], now: float) -> bool:
        changed = False
        for mid in [m for m in pool["keys"] if m not in ids]:
            del pool["keys"][mid]      # a key the person removed from the pool
            changed = True
        for entry in pool["keys"].values():
            changed = _rebase(entry, now) or changed
            for skip in entry["models"].values():
                changed = _rebase(skip, now) or changed
        return changed

    # -- the public operations ----------------------------------------------

    def pick(self, pool_id: str, member_ids: List[str], model: str = "") -> Any:
        """``Ready`` (send with this key), ``Waiting`` (try again at
        ``next_try_at``) or ``Paused`` (every key is on the hour wait)."""
        with self._lock:
            self._reload()
            now = self._clock()
            ids = list(dict.fromkeys(m for m in (member_ids or []) if isinstance(m, str) and m))
            pool = self._pool(pool_id)
            changed = self._tidy(pool, ids, now)
            keys = pool["keys"]
            result: Any
            if not ids:
                result = Paused((), None)
            else:
                cur = pool["current"]
                if cur in ids and not pool["current_failed"] and self._back_at(keys.get(cur), model) <= now:
                    result = Ready(cur, now)
                else:
                    start = ids.index(cur) + 1 if cur in ids else 0
                    order = ids[start:] + ids[:start]
                    choice = next((m for m in order if self._back_at(keys.get(m), model) <= now), None)
                    if choice is not None:
                        pool["current"], pool["current_failed"] = choice, False
                        changed = True
                        result = Ready(choice, now)
                    else:
                        result = self._not_ready(keys, ids, model, now)
            if changed:
                self._write()
            return result

    def _not_ready(self, keys: Dict[str, Any], ids: List[str], model: str, now: float) -> Any:
        backs = {m: self._back_at(keys.get(m), model) for m in ids}
        first = min(backs.values())
        if not all(self._long_wait(keys.get(m), model, now) for m in ids):
            return Waiting(first)
        reasons = []
        for m in ids:
            entry = keys[m]
            skip = self._model_wait(entry, model)
            kind = CANNOT_REACH_MODEL if skip and skip["not_before"] > now else entry["kind"]
            reasons.append(KeyReason(m, kind, backs[m], entry["streak"]))
        return Paused(tuple(reasons), first)

    def record_failure(self, pool_id: str, member_id: str, kind: str,
                       retry_after_s: Any = None, started_at: Optional[float] = None,
                       model: str = "") -> None:
        """Rest ``member_id`` after a key-specific ``kind`` of error (a
        ``not_key_specific`` one changes nothing). ``started_at`` is when the
        failed request began (``Ready.started_at``): a failure from a request
        that began before this key's last recorded failure is the same lap."""
        if kind not in _KEY_KINDS or not isinstance(member_id, str) or not member_id:
            return
        with self._lock:
            self._reload()
            now = self._clock()
            pool = self._pool(pool_id)
            entry = pool["keys"].setdefault(member_id, _fresh_entry())
            named = _retry_after(retry_after_s)
            if kind == CANNOT_REACH_MODEL and model:
                wait = max(HOUR_S, named or 0.0)
                entry["models"][model] = {"not_before": now + wait, "set_at": now, "wait_s": wait}
            else:
                self._rest(entry, kind, named, started_at, now)
                if pool["current"] == member_id:
                    pool["current_failed"] = True
            self._write()

    @staticmethod
    def _rest(entry: Dict[str, Any], kind: str, named: Optional[float],
              started_at: Optional[float], now: float) -> None:
        same_lap = (started_at is not None and entry["last_failed_at"] > 0
                    and entry["last_failed_at"] >= _num(started_at))
        if not same_lap:
            entry["streak"] += 1
        streak = max(1, entry["streak"])
        if streak >= LAPS_TO_HOUR:
            wait = max(HOUR_S, named or 0.0)
        else:
            wait = max(named or 0.0, LAP_FLOOR_S[streak - 1])
        until = now + wait
        if same_lap:
            until = max(until, entry["not_before"])
        entry.update(kind=kind, not_before=until, set_at=now, wait_s=until - now,
                     hour_wait=(until - now) >= HOUR_S or (same_lap and entry["hour_wait"]),
                     last_failed_at=now)

    def record_success(self, pool_id: str, member_id: str, model: str = "") -> None:
        """A good answer: the key's count goes to zero, its rest ends, its
        skip for ``model`` is lifted, and it is the pool's current key."""
        if not isinstance(member_id, str) or not member_id:
            return
        with self._lock:
            self._reload()
            pool = self._pool(pool_id)
            old = pool["keys"].get(member_id)
            entry = _fresh_entry()
            if old:
                entry["models"] = {m: w for m, w in old["models"].items() if m != model}
            pool["keys"][member_id] = entry
            pool["current"], pool["current_failed"] = member_id, False
            self._write()

    def now(self) -> float:
        """This state's clock (wall-clock; a test's fake one)."""
        return self._clock()

    def current_of(self, pool_id: str, member_ids: List[str]) -> Optional[str]:
        """The pool's current key while it is still a member, else None.
        Read only: unlike ``pick`` it never moves the pool on."""
        with self._lock:
            self._reload()
            current = self._data["pools"].get(str(pool_id), {}).get("current")
            return current if current in (member_ids or []) else None

    def forget_pool(self, pool_id: str) -> None:
        """Drop a deleted pool's state -- its resting keys and its current
        key -- so nothing of it is read again (keypool-b2b, b1 nit 2)."""
        with self._lock:
            self._reload()
            if self._data["pools"].pop(str(pool_id), None) is not None:
                self._write()

    def snapshot(self, pool_id: str, member_ids: List[str]) -> Dict[str, Dict[str, Any]]:
        """Each key's state for a page: its last error kind, its count, when
        it is ready (``None`` = now; after a clock set back, the same rebased
        time ``pick`` uses) and whether it is on the hour wait."""
        with self._lock:
            self._reload()
            now = self._clock()
            keys = self._data["pools"].get(str(pool_id), {}).get("keys", {})
            out = {}
            for mid in member_ids or []:
                entry = keys.get(mid)
                wait = dict(entry) if entry else None
                if wait:
                    _rebase(wait, now)         # pick()'s rebased time, on a copy: read only
                ready_at = wait["not_before"] if wait and wait["not_before"] > now else None
                out[mid] = {"kind": entry["kind"] if entry else "",
                            "streak": entry["streak"] if entry else 0, "ready_at": ready_at,
                            "hour_wait": bool(entry and entry["hour_wait"] and ready_at is not None)}
            return out


_STATES: Dict[str, KeyPoolState] = {}
_STATES_LOCK = threading.Lock()


def state_for(relay_dir: str, clock: Callable[[], float] = time.time) -> KeyPoolState:
    """The one ``KeyPoolState`` for ``relay_dir`` in this process."""
    key = os.path.normcase(os.path.abspath(relay_dir))
    with _STATES_LOCK:
        if key not in _STATES:
            _STATES[key] = KeyPoolState(relay_dir, clock)
        return _STATES[key]


# ---------------------------------------------------------------------------
# The words for a paused pool (brief point 39)
# ---------------------------------------------------------------------------

_ONE = {CREDIT: "it is out of credit", REFUSED: "it was refused", RATE: "it is rate-limited",
        QUOTA: "it is over its usage limit", CANNOT_REACH_MODEL: "it cannot use this model"}
_MANY = {CREDIT: "out of credit", REFUSED: "refused", RATE: "rate-limited",
         QUOTA: "over its usage limit", CANNOT_REACH_MODEL: "cannot use this model"}


def local_hhmm(when: float) -> str:
    try:
        return time.strftime("%H:%M", time.localtime(when))
    except (OverflowError, OSError, ValueError):
        return "a later time"


def paused_message(pool_name: str, paused: Any,
                   fmt_time: Optional[Callable[[float], str]] = None) -> str:
    """"All 4 keys in Work are paused: 2 out of credit, 1 refused, 1
    rate-limited. The first one is tried again at 20:14." -- or "" when
    ``paused`` is not a ``Paused``."""
    if not isinstance(paused, Paused):
        return ""
    label = " ".join(str(pool_name or "").split()) or "this key pool"
    reasons = paused.reasons
    if not reasons:
        return "%s has no keys to use. Add a key to %s in Settings." % (label, label)
    when = (fmt_time or local_hhmm)(paused.first_back_at) if paused.first_back_at else ""
    if len(reasons) == 1:
        head = "The only key in %s is paused: %s." % (label, _ONE.get(reasons[0].kind, "it is unavailable"))
        tail = " It is tried again at %s." % when if when else ""
        return head + tail
    counts: Dict[str, int] = {}
    for reason in reasons:
        counts[reason.kind] = counts.get(reason.kind, 0) + 1
    groups = ", ".join("%d %s" % (n, _MANY.get(k, "unavailable")) for k, n in counts.items())
    lead = "Both keys" if len(reasons) == 2 else "All %d keys" % len(reasons)
    tail = " The first one is tried again at %s." % when if when else ""
    return "%s in %s are paused: %s.%s" % (lead, label, groups, tail)


__all__ = ["HOUR_S", "LAPS_TO_HOUR", "LAP_FLOOR_S", "STATE_FILE", "KeyPoolState", "KeyReason",
           "NOT_KEY_SPECIFIC", "Paused", "Ready", "Waiting", "local_hhmm", "paused_message", "state_for"]
