"""
SSE Header Emitter
==================
Low-level SSE plumbing: writes the HTTP response line and required
headers for a Server-Sent Events connection, and provides a best-effort
error framing helper for degenerate stream states.

Extracted from ``engine_rebuild_stream.py`` as part of the SB-2.9 K2
decomposition to keep each module under the Section 9 anti-monolith ceiling.

The ``write_sse_error`` helper routes through ``WireEventCatalog`` so the
``error`` wire-event name is validated at emission time rather than embedded
as a scattered literal string.  This closes the psi phantom-emission path
where the error frame bypassed the catalog entirely.
"""

import json

from server.engine_rebuild.sse_event_catalog import WireEventCatalog
from server.engine_rebuild.sse_format import format_sse_event
from server.engine_rebuild.stream_events import MentionNotesEvent


def send_sse_headers(handler):
    """Emit the HTTP response line and SSE-required headers."""
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Cache-Control", "no-cache")
    handler.send_header("Connection", "close")
    handler.end_headers()


def write_mention_notes(handler, notes):
    """mentionexpand: tell the person what happened to the files they
    @-mentioned that the model did not get whole -- the same sentences the
    model got. Nothing is written when there are none. A dropped client
    raises here, as on any other frame, for the stream's own handler.
    """
    if not notes:
        return
    frame = format_sse_event(MentionNotesEvent(notes=tuple(notes)))
    handler.wfile.write(frame.encode("utf-8"))
    handler.wfile.flush()


def open_sse_stream(handler, mention_notes=()):
    """Open the stream: the headers, then the mention notes if there are any.

    The one call the stream route makes before the agent loop, so the route
    file (past the section-9 size line) did not grow for mentionexpand.
    """
    send_sse_headers(handler)
    write_mention_notes(handler, mention_notes)


def write_sse_error(handler, message: str):
    """Best-effort: push an SSE error frame before the connection closes.

    The ``error`` event name is validated against ``WireEventCatalog`` so
    a catalog misconfiguration is caught here rather than silently placing
    an unregistered frame on the wire.
    """
    try:
        event_name = WireEventCatalog.control_wire_name("error")
        payload = json.dumps({"error": message}, separators=(",", ":"))
        frame = f"event: {event_name}\ndata: {payload}\n\n"
        handler.wfile.write(frame.encode("utf-8"))
        handler.wfile.flush()
    except Exception:
        pass
