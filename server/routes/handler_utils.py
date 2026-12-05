"""
T7.2 Handler Utilities — Shared helpers for route handler modules.

Provides convenience wrappers around the raw ``RelayHandler`` methods
for common patterns (JSON responses, body parsing, errors).

Nothing here writes a CORS header. It used to write
``Access-Control-Allow-Origin: *``, which told every website the person
visits that it may read the reply; that grant was removed tree-wide on
2026-09-16 and the IDE's own frontend never needed it, being served from the
same origin. Who may CALL the API is decided before a handler runs, by
``server/origin_guard.py``.
"""

import json


def read_json_body(handler):
    """Read and parse a JSON POST body from the handler.

    Returns the parsed dict/list, or ``None`` on failure (sends 400).
    """
    try:
        content_length = int(handler.headers.get("Content-Length", 0))
        raw = handler.rfile.read(content_length) if content_length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))
    except Exception as e:
        send_json_error(handler, f"Invalid JSON body: {e}", status=400)
        return None


def send_json_response(handler, data, status=200):
    """Send a JSON response: status, ``Content-Type``, ``Content-Length``, body.

    >>> NO CORS HEADER. The docstring said "with standard CORS headers" until
    2026-09-16 and had not written one since the wildcard was removed -- a
    maintainer reading it would have believed the grant was still being made
    (CQ finding F5). <<<
    """
    payload = json.dumps(data).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(payload)))
    handler.end_headers()
    handler.wfile.write(payload)


def send_json_error(handler, message, status=500):
    """Send a JSON error response."""
    send_json_response(handler, {"ok": False, "error": str(message)}, status=status)


def save_refusal_body(exc) -> dict:
    """The reply to a Settings save that ``protected_integrity`` refused because
    a command still running had changed the file (permsafe-B round 2, spec
    R2-4). ``message`` is the sentence the screen shows; ``error`` carries the
    same sentence for callers that read that field; ``reason`` is the name a
    caller may branch on."""
    return {"ok": False, "error": str(exc), "message": str(exc),
            "reason": "tampered_during_save"}


def is_save_refusal(exc) -> bool:
    from server.engine_rebuild.confinement.protected_integrity import TamperedDuringSave
    return isinstance(exc, TamperedDuringSave)


def send_save_error(handler, exc, status=500):
    """The error reply of a Settings save: a refused save answers 409 with
    `save_refusal_body` (the person can act on it -- wait, then save again);
    any other failure keeps its ``status``."""
    if is_save_refusal(exc):
        send_json_response(handler, save_refusal_body(exc), status=409)
    else:
        send_json_error(handler, str(exc), status=status)


def send_json_ok(handler, extra=None):
    """Send a JSON ``{"ok": true, ...}`` response."""
    data = {"ok": True}
    if extra and isinstance(extra, dict):
        data.update(extra)
    send_json_response(handler, data)
