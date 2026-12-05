"""How many calls this IDE made to a model provider, and how they went.

The counters behind ``/api/stats``: every outbound request to a provider,
kept in memory with a 24-hour window and a 50,000-event ceiling, persisted
to ``relay/outbound_stats.json`` every few seconds by a background thread so
a restart does not reset the person's totals to zero.

Lifted out of ``server.py`` on 2026-09-16 (serverbody) because that file was
1582 lines against a 1000-line ceiling, and because counting requests is not
the HTTP server's job.  The code is the code that was there; what changed is
where it lives and that the file path is now handed in rather than read off
a module global.

    from server import outbound_stats
    outbound_stats.begin(os.path.join(relay_dir, "outbound_stats.json"))
    outbound_stats.record_outbound_request("anthropic", "claude-opus-5", "/v1/messages")

>>> ``begin()`` IS WHAT TOUCHES THE WORLD. Importing this module starts no
    thread and opens no file: it only defines the counters.  That is the same
    rule ``server.py`` itself now follows, and for the same reason. <<<
"""
import json
import os
import threading
import time
from collections import defaultdict, deque

#: Where the counters are persisted.  Set by ``begin()``; until then there is
#: nowhere to save to, and ``save_outbound_stats_to_disk()`` says so.
OUTBOUND_STATS_FILE = None

#: When this run started -- reported to the UI so a rate can be worked out
#: from a total.  Set by ``begin()``, so it is the moment the IDE started
#: rather than the moment some tool happened to import this file.
SERVER_STARTED_AT = None


def begin(stats_file):
    """Point the counters at a file, mark the start, load, and persist.

    Called once, from the IDE's startup.  Everything with a side effect in
    this module happens here or below it.
    """
    global OUTBOUND_STATS_FILE, SERVER_STARTED_AT
    OUTBOUND_STATS_FILE = stats_file
    SERVER_STARTED_AT = time.time()
    load_outbound_stats_from_disk()
    start_outbound_stats_persistence()

OUTBOUND_STATS_LOCK = threading.Lock()
OUTBOUND_REQUEST_EVENTS = deque(maxlen=50000)
OUTBOUND_REQUEST_TOTAL = 0
OUTBOUND_REQUEST_TOTAL_BY_KEY = defaultdict(int)
OUTBOUND_REQUEST_ERROR_TOTAL = 0
OUTBOUND_REQUEST_ERROR_BY_KEY = defaultdict(int)
OUTBOUND_STATS_DIRTY = False
OUTBOUND_STATS_SAVE_INTERVAL_SECS = 5

def _safe_int(v, default=0):
    try:
        return int(v)
    except Exception:
        return default

def _prune_outbound_events_locked(now_ts=None):
    """Prune events older than 24 hours from the deque (must hold OUTBOUND_STATS_LOCK)."""
    now_ts = now_ts or time.time()
    day_cutoff = now_ts - 86400
    while OUTBOUND_REQUEST_EVENTS:
        e0 = OUTBOUND_REQUEST_EVENTS[0]
        ts = e0.get('ts') if isinstance(e0, dict) else None
        if isinstance(ts, (int, float)) and ts < day_cutoff:
            OUTBOUND_REQUEST_EVENTS.popleft()
        else:
            break

def load_outbound_stats_from_disk():
    """Load persisted outbound stats from disk on startup."""
    global OUTBOUND_REQUEST_TOTAL, OUTBOUND_REQUEST_ERROR_TOTAL, OUTBOUND_STATS_DIRTY

    path = OUTBOUND_STATS_FILE
    if not path:
        # begin() has not run, so there is nowhere to load from. Not an
        # error: it is what a reader of this module looks like.
        return
    if not os.path.exists(path):
        return

    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except Exception as e:
        print(f"⚠️ [Stats] Failed to load outbound stats: {e}")
        return

    outbound = data.get('outbound') if isinstance(data, dict) else None
    if not isinstance(outbound, dict):
        outbound = data if isinstance(data, dict) else {}

    total = outbound.get('total', 0)
    total_by_key = outbound.get('total_by_key', {})
    error_total = outbound.get('error_total', 0)
    errors_by_key = outbound.get('errors_by_key', {})
    events = outbound.get('events', [])

    now = time.time()
    day_cutoff = now - 86400

    cleaned_events = []
    if isinstance(events, list):
        for ev in events:
            if not isinstance(ev, dict):
                continue
            ts = ev.get('ts')
            if isinstance(ts, (int, float)) and ts >= day_cutoff:
                cleaned_events.append(ev)
    cleaned_events.sort(key=lambda x: x.get('ts', 0))

    with OUTBOUND_STATS_LOCK:
        OUTBOUND_REQUEST_TOTAL = _safe_int(total)
        OUTBOUND_REQUEST_ERROR_TOTAL = _safe_int(error_total)

        OUTBOUND_REQUEST_TOTAL_BY_KEY.clear()
        if isinstance(total_by_key, dict):
            for k, v in total_by_key.items():
                OUTBOUND_REQUEST_TOTAL_BY_KEY[k] = _safe_int(v)

        OUTBOUND_REQUEST_ERROR_BY_KEY.clear()
        if isinstance(errors_by_key, dict):
            for k, v in errors_by_key.items():
                OUTBOUND_REQUEST_ERROR_BY_KEY[k] = _safe_int(v)

        OUTBOUND_REQUEST_EVENTS.clear()
        OUTBOUND_REQUEST_EVENTS.extend(cleaned_events)

        OUTBOUND_STATS_DIRTY = False

    print(f"📊 [Stats] Loaded outbound stats: total={OUTBOUND_REQUEST_TOTAL}, events={len(cleaned_events)}")

def save_outbound_stats_to_disk(force=False):
    """Save outbound stats to disk (atomic write via temp file)."""
    global OUTBOUND_STATS_DIRTY

    snapshot = None
    with OUTBOUND_STATS_LOCK:
        if not force and not OUTBOUND_STATS_DIRTY:
            return

        now = time.time()
        _prune_outbound_events_locked(now_ts=now)

        snapshot = {
            "version": 1,
            "saved_at": now,
            "outbound": {
                "total": OUTBOUND_REQUEST_TOTAL,
                "total_by_key": dict(OUTBOUND_REQUEST_TOTAL_BY_KEY),
                "error_total": OUTBOUND_REQUEST_ERROR_TOTAL,
                "errors_by_key": dict(OUTBOUND_REQUEST_ERROR_BY_KEY),
                "events": list(OUTBOUND_REQUEST_EVENTS),
            },
        }

        OUTBOUND_STATS_DIRTY = False

    if not OUTBOUND_STATS_FILE:
        # Nowhere to save to. Say so once rather than raising inside a
        # background thread every few seconds.
        print("[Stats] No stats file configured -- call begin() first.")
        return

    try:
        stats_dir = os.path.dirname(OUTBOUND_STATS_FILE)
        if stats_dir:
            os.makedirs(stats_dir, exist_ok=True)

        tmp_path = OUTBOUND_STATS_FILE + ".tmp"
        with open(tmp_path, 'w', encoding='utf-8') as f:
            json.dump(snapshot, f)

        os.replace(tmp_path, OUTBOUND_STATS_FILE)
    except Exception as e:
        print(f"⚠️ [Stats] Failed to save outbound stats: {e}")
        with OUTBOUND_STATS_LOCK:
            OUTBOUND_STATS_DIRTY = True

#: Other small jobs that ride this timer instead of starting a thread each
#: (droppath D4: the 30-day chat-copy sweep). Each is called once per tick and
#: throttles itself; one failing never stops the save or the others.
_PERIODIC = []


def add_periodic(fn):
    """Run ``fn()`` on every tick of the stats timer."""
    _PERIODIC.append(fn)


def _tick():
    """One beat of the timer: save the stats if dirty, then the periodic jobs."""
    try:
        save_outbound_stats_to_disk(force=False)
    except Exception as e:
        print(f"⚠️ [Stats] Persist loop error: {e}")
    for fn in list(_PERIODIC):
        try:
            fn()
        except Exception as e:
            print(f"[Stats] Periodic job error: {e}")


def _outbound_stats_persist_loop():
    """Background thread loop that saves stats every N seconds if dirty."""
    while True:
        time.sleep(OUTBOUND_STATS_SAVE_INTERVAL_SECS)
        _tick()

def start_outbound_stats_persistence():
    """Start the background persistence thread."""
    threading.Thread(target=_outbound_stats_persist_loop, daemon=True).start()

def _outbound_key(provider_type, model):
    provider_type = provider_type or 'unknown'
    model = model or 'unknown'
    return f"{provider_type}:{model}"

def get_outbound_stats_snapshot():
    """Return a thread-safe snapshot of outbound request stats for /api/stats."""
    now = time.time()
    with OUTBOUND_STATS_LOCK:
        events = list(OUTBOUND_REQUEST_EVENTS)
        totals_by_key = dict(OUTBOUND_REQUEST_TOTAL_BY_KEY)
        errors_by_key = dict(OUTBOUND_REQUEST_ERROR_BY_KEY)
        total = OUTBOUND_REQUEST_TOTAL
        total_errors = OUTBOUND_REQUEST_ERROR_TOTAL
    return {
        "now": now,
        "events": events,
        "totals_by_key": totals_by_key,
        "errors_by_key": errors_by_key,
        "total": total,
        "total_errors": total_errors,
        "buffer_max": OUTBOUND_REQUEST_EVENTS.maxlen,
        "server_started_at": SERVER_STARTED_AT,
    }

def record_outbound_request(provider_type, model, endpoint, chat_file=None, agent_id=None, ok=None, status_code=None):
    global OUTBOUND_REQUEST_TOTAL, OUTBOUND_REQUEST_ERROR_TOTAL, OUTBOUND_STATS_DIRTY
    evt = {
        "ts": time.time(),
        "provider": provider_type or 'unknown',
        "model": model or 'unknown',
        "endpoint": endpoint,
        "chat": chat_file,
        "agent_id": agent_id,
        "ok": ok,
        "status_code": status_code,
    }

    key = _outbound_key(provider_type, model)
    with OUTBOUND_STATS_LOCK:
        OUTBOUND_REQUEST_EVENTS.append(evt)
        OUTBOUND_REQUEST_TOTAL += 1
        OUTBOUND_REQUEST_TOTAL_BY_KEY[key] += 1
        if ok is False:
            OUTBOUND_REQUEST_ERROR_TOTAL += 1
            OUTBOUND_REQUEST_ERROR_BY_KEY[key] += 1
        _prune_outbound_events_locked(now_ts=evt["ts"])
        OUTBOUND_STATS_DIRTY = True
