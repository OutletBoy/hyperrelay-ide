"""The ``fill`` part of the ``context_stats`` frame: the chat's true size.

Plan: docs/PLANS/loop-mods/2026-11-20-chatsize-the-seat-sees-its-true-size-and-steers-its-refresh-point.md
(Revision 2026-11-21 03:10, C1).

It lives in its own module so the event list (``stream_events``) and the wire
catalog (``sse_event_catalog``), both at the section-9 size line, do not grow:
``stream_events`` re-exports ``ContextFill`` and the catalog takes its schema
from ``FILL_SCHEMA``. Imports nothing from ``engine_rebuild``, so neither of
those modules can import it in a cycle.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ContextFill:
    """The chat's true size as last read (built by ``context_fill.wire_fill``):
    the last provider call's whole prompt, the model's window, whether that
    window is known (False: the capability floor stands in), the basis the
    size was read on, and the reading's age in whole seconds when the frame
    was built. A reading, never a sum."""
    tokens: int
    window: int
    window_known: bool
    basis: str
    age_sec: int


# The wire schema of ``ContextStatsEvent.fill``: the object above, or null
# when no call of this chat has reported a usable size yet.
FILL_SCHEMA: dict = {
    "type": ["object", "null"],
    "properties": {
        "tokens": {"type": "integer"},
        "window": {"type": "integer"},
        "window_known": {"type": "boolean"},
        "basis": {"type": "string"},
        "age_sec": {"type": "integer"},
    },
}
