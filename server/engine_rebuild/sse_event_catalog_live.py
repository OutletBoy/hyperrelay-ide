"""Rebuild Engine -- wire-catalog entries for the live-output events (liveout-b1).

``ToolOutputDelta`` (tool_output_delta) and ``ToolRunning`` (tool_running), built
from each event's own ``WIRE`` attribute (server/engine_rebuild/tool_progress.py),
as ``sse_event_catalog_notices`` does for the notice events.
``WireEventCatalog._build_typed_map`` merges them in; the catalog stays the
single registry. Both are shown on the page and never saved into the reply.
"""
from __future__ import annotations

from typing import Any


def live_entries(entry_cls: Any) -> dict[type, Any]:
    """The live-output entries, built with the catalog's own entry class."""
    from server.engine_rebuild.tool_progress import ToolOutputDelta, ToolRunning
    return {
        ToolOutputDelta: entry_cls(**ToolOutputDelta.WIRE),
        ToolRunning: entry_cls(**ToolRunning.WIRE),
    }
