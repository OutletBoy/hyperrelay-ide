"""
Best-effort broadcast of roster mutations (add / edit / delete) on StreamBroker.

Part a of modeldefaults (2026-11-22): whenever a saved seat is added, edited,
or deleted through /api/agents/manage, every open window hears one
'roster_changed' SSE event with a strictly rising process-local sequence number
so its chat model picker (js/services/roster-change-follow.js) refreshes
without a reload.

Mirrors server/agent_roster_order.py broadcast_order: never raises, never
blocks a save that already wrote roster.json.
"""
from __future__ import annotations

import threading

ALLOWED_CHANGES = ("added", "edited", "deleted")

_SEQ_LOCK = threading.Lock()
_SEQ = 0


def next_seq() -> int:
    """Return the next strictly rising sequence number for roster_changed."""
    global _SEQ
    with _SEQ_LOCK:
        _SEQ += 1
        return _SEQ


def current_seq() -> int:
    """Return the most recently issued sequence number (0 before any broadcast)."""
    with _SEQ_LOCK:
        return _SEQ


def broadcast_roster_changed(
    seat: str,
    change: str,
    origin: str = "api",
    *,
    name: str = "",
) -> int:
    """Broadcast a 'roster_changed' event to all connected SSE clients.

    Best-effort: logs and returns the issued sequence number if the broker
    cannot broadcast, so a completed save to roster.json always stands.
    """
    seq = next_seq()
    payload = {
        "seat": str(seat or ""),
        "change": str(change or ""),
        "seq": seq,
        "origin": str(origin or "api"),
    }
    if name:
        payload["name"] = str(name)
    try:
        from server.engine.stream_broker import StreamBroker

        StreamBroker.get_instance().broadcast_event("roster_changed", payload)
    except Exception as exc:
        print(f"[WARN] roster_changed broadcast skipped: {type(exc).__name__}: {exc}")
    return seq
