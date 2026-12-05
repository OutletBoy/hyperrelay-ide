"""
T7.2 Route Handlers — Agentic Loop & Session

Handles: /api/agent/v1/subscribe (the page's live-event feed), /api/agent/v1/status,
         /api/agent/v1/stop. /api/agent/v1/chat and /api/agent/v1/approve ran the
         old engine's turn and now answer the plain refusal (oneengine-a,
         server/routes/one_engine.py).

Agent CRUD endpoints (/api/agents/*) are in agents.py.
"""

import builtins
import json
import sys
import queue as _queue

from server.routes.one_engine import refuse
from server.routes.shared_state import state
from server.routes.handler_utils import send_json_response, send_json_error, read_json_body


def _print_safe(*args, **kwargs):
    try:
        builtins.print(*args, **kwargs)
    except UnicodeEncodeError:
        file_obj = kwargs.get("file", sys.stdout)
        encoding = getattr(file_obj, "encoding", None) or "utf-8"
        safe_args = [
            str(arg).encode(encoding, errors="backslashreplace").decode(encoding)
            for arg in args
        ]
        builtins.print(*safe_args, **kwargs)


print = _print_safe


# ═══════════════════════════════════════════════════════════════════
# GET handlers
# ═══════════════════════════════════════════════════════════════════

def handle_get(handler, path, query):
    """Handle GET requests for agentic session endpoints.
    Returns True if handled, False to fall through."""
    if path == '/api/agent/v1/subscribe':
        return _get_subscribe(handler, query)
    elif path.startswith('/api/agent/v1/status'):
        return _get_status(handler, query)
    return False


# ═══════════════════════════════════════════════════════════════════
# POST handlers
# ═══════════════════════════════════════════════════════════════════

def handle_post(handler, path):
    """Handle POST requests for agentic session endpoints.
    Returns True if handled, False to fall through."""
    if path == '/api/agent/v1/chat':
        return _post_chat(handler)
    elif path == '/api/agent/v1/approve':
        return _post_approve(handler)
    elif path == '/api/agent/v1/stop':
        return _post_stop(handler)
    return False


# ═══════════════════════════════════════════════════════════════════
# GET endpoint implementations
# ═══════════════════════════════════════════════════════════════════

def _get_subscribe(handler, query=None):
    """GET /api/agent/v1/subscribe — Long-lived SSE subscription (StreamBroker).

    Optional ``?chat=`` keys the existing transport by chat id so a window
    showing one chat does not apply another chat's chatsync events.
    """
    from server.engine.stream_broker import StreamBroker

    chat_id = None
    if query:
        raw = query.get("chat")
        if raw:
            chat_id = raw[0] if isinstance(raw, list) else raw

    handler.send_response(200)
    handler.send_header('Content-Type', 'text/event-stream')
    handler.send_header('Cache-Control', 'no-cache')
    handler.send_header('Connection', 'keep-alive')
    handler.send_header('X-Accel-Buffering', 'no')
    handler.end_headers()

    broker = StreamBroker.get_instance()
    sub_id, sub_queue = broker.subscribe(chat_id=chat_id)
    HEARTBEAT_INTERVAL = 15  # seconds
    HEARTBEAT_SSE = "event: heartbeat\ndata: {}\n\n"

    try:
        # If a stream is already active, send the active stream info
        # so a late-joining IDE can catch up
        active = broker.get_active_stream_info()
        if active:
            info_event = f"event: stream_active\ndata: {json.dumps(active)}\n\n"
            handler.wfile.write(info_event.encode('utf-8'))
            handler.wfile.flush()

        while True:
            try:
                event_str = sub_queue.get(timeout=HEARTBEAT_INTERVAL)
                handler.wfile.write(event_str.encode('utf-8'))
                handler.wfile.flush()
            except _queue.Empty:
                # No events — send heartbeat to keep connection alive
                try:
                    handler.wfile.write(HEARTBEAT_SSE.encode('utf-8'))
                    handler.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    break  # Client disconnected
            except (BrokenPipeError, ConnectionResetError, OSError):
                break  # Client disconnected
    finally:
        broker.unsubscribe(sub_id)

    return True


def _get_status(handler, query):
    """GET /api/agent/v1/status — Session status for tool approval polling."""
    import urllib.parse

    # Use query dict from dispatch if available, fall back to parsing
    session_id = query.get('session_id', [None])[0] if query else None
    if session_id is None:
        parsed_query = urllib.parse.parse_qs(urllib.parse.urlparse(handler.path).query)
        session_id = parsed_query.get('session_id', [None])[0]

    handler.send_response(200)
    handler.send_header('Content-type', 'application/json')
    handler.end_headers()

    if not session_id:
        handler.wfile.write(json.dumps({"error": "Missing session_id"}).encode('utf-8'))
        return True

    try:
        from uuid import UUID
        from server.core import get_session_manager
        session_manager = get_session_manager(state.relay_dir)
        session = session_manager.get_session(UUID(session_id))

        if session:
            handler.wfile.write(json.dumps({
                "exists": True,
                "state": session.current_state.value,
                "session_id": session_id
            }).encode('utf-8'))
        else:
            handler.wfile.write(json.dumps({
                "exists": False,
                "state": "IDLE",
                "session_id": session_id
            }).encode('utf-8'))
    except Exception as e:
        handler.wfile.write(json.dumps({
            "exists": False,
            "state": "IDLE",
            "error": str(e)
        }).encode('utf-8'))
    return True


# ═══════════════════════════════════════════════════════════════════
# POST endpoint implementations
# ═══════════════════════════════════════════════════════════════════

def _post_chat(handler):
    """POST /api/agent/v1/chat -- the old engine's send. Removed (oneengine-a).

    Every send runs on the new engine (/api/engine-rebuild/chat). A cached tab,
    a script, or a send in flight at upgrade time gets the plain refusal and
    nothing runs.
    """
    return refuse(handler, '/api/agent/v1/chat')


def _post_approve(handler):
    """POST /api/agent/v1/approve -- resumed an old-engine turn. Removed (oneengine-a).

    The new engine's approvals go to /api/engine-rebuild/approve.
    """
    return refuse(handler, '/api/agent/v1/approve')


def _post_stop(handler):
    """POST /api/agent/v1/stop — Stop agentic session."""
    try:
        content_length = int(handler.headers['Content-Length'])
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8'))

        route_handler = state.create_route_handler(
            project_root=state.get_active_project_root(),
            relay_dir=state.relay_dir,
            chats_dir=state.chats_dir
        )

        result = route_handler.handle_stop(data.get('session_id'))

        handler.send_response(200 if result.get('success') else 500)
        handler.send_header('Content-Type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps(result).encode('utf-8'))

    except Exception as e:
        print(f"❌ [Stop] Error: {e}")
        handler.send_response(500)
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
    return True
