import traceback

from server.core import get_session_manager, AgentState
from server.engine.heartbeat.heartbeat_service import get_heartbeat_service
from server.engine.heartbeat.runtime_control import force_stop_runtime
from server.engine.providers.stream_registry import abort_active_stream
from server.routes.handler_utils import read_json_body, send_json_error, send_json_response
from server.routes.shared_state import state
from server.routes.one_engine import HEARTBEAT_ON_OLD_ENGINE, refuse


def handle_get(handler, path, query):
    if path == "/api/heartbeat/status":
        return _get_status(handler, query)
    return False


def handle_post(handler, path):
    if path == "/api/heartbeat/start":
        return _post_start(handler)
    if path == "/api/heartbeat/stop":
        return _post_stop(handler)
    return False


def _get_service():
    return get_heartbeat_service(
        project_root=state.get_active_project_root(),
        relay_dir=state.relay_dir,
        chats_dir=state.chats_dir,
        route_handler_factory=state.create_route_handler,
    )


def _get_status(handler, query):
    try:
        agent_id = query.get("agent_id", [None])[0] if query else None
        chat_file = query.get("chat", [None])[0] if query else None
        if not chat_file and query:
            chat_file = query.get("chat_file", [None])[0]
        send_json_response(handler, {"ok": True, **_get_service().get_status(agent_id, chat_file=chat_file)})
    except Exception as exc:
        send_json_error(handler, str(exc))
    return True


def _post_start(handler):
    """POST /api/heartbeat/start -- refused (oneengine-a).

    Each beat ran as a turn of the old engine, which no one may reach. Status
    and stop stay open so nothing is left running; the start returns when
    Heartbeat moves to the new engine (oneengine-remove).
    """
    return refuse(handler, "/api/heartbeat/start", HEARTBEAT_ON_OLD_ENGINE)


def _post_stop(handler):
    try:
        data = read_json_body(handler)
        if data is None:
            return True
        agent_id = str(data.get("agent_id") or "").strip()
        chat_file = data.get("chat") or data.get("chat_file")
        force = bool(data.get("force", False))
        if not agent_id:
            send_json_error(handler, "Missing agent_id", status=400)
            return True
        service = _get_service()
        session = force_stop_runtime(service, agent_id=agent_id, chat_file=chat_file) if force else service.stop(agent_id, chat_file=chat_file)

        # ── BUG-11 FIX: Reset the bound agentic session to IDLE ──────────
        # Stopping the heartbeat daemon only kills the timer thread. If a
        # beat was in-flight, the agentic session remains in EXECUTING /
        # THINKING / OBSERVING. Without this reset, the next regular prompt
        # re-uses the stale session and resumes the old heartbeat execution.
        # GUARD: Only reset if a heartbeat was actually stopped (session is
        # not None). Otherwise we'd kill a legitimate non-heartbeat session.
        if session is not None:
            _reset_bound_session(chat_file, service.project_root)

        send_json_response(handler, {"ok": True, "session": session, "status": service.get_status(agent_id, chat_file=chat_file)})
    except Exception as exc:
        traceback.print_exc()
        send_json_error(handler, str(exc))
    return True


def _reset_bound_session(chat_file, project_root):
    """Save partial response, abort active stream, and force-reset session.

    Uses the route handler's handle_stop() to persist any streamed content
    (tool calls, text, thoughts) from the streaming accumulator before
    resetting the session to IDLE.  This ensures heartbeat beat content that
    was already rendered in the UI survives across page refreshes and new
    prompts (BUG-12 FIX).
    """
    if not chat_file:
        return
    try:
        sm = get_session_manager()
        session_id = sm.get_session_id_for_chat(chat_file, project_root)
        if session_id is None:
            return
        session = sm.get_session(session_id)
        if session is None:
            return
        if session.current_state == AgentState.IDLE:
            return  # Already idle, nothing to do

        # ── BUG-12 FIX: Use handle_stop() to persist partial response ────
        # handle_stop() does three things atomically:
        #   1. Aborts the active LLM HTTP stream
        #   2. Retrieves the streaming accumulator and saves partial content
        #   3. Force-resets the session to IDLE
        try:
            handler = state.create_route_handler(
                project_root=state.get_active_project_root(),
                relay_dir=state.relay_dir,
                chats_dir=state.chats_dir,
            )
            result = handler.handle_stop(str(session_id), stop_reason="heartbeat_stop")
            if result.get("persisted_partial"):
                print(f"� [Heartbeat Stop] Saved partial response for session {str(session_id)[:8]}...")
            if result.get("success"):
                print(f"♻️ [Heartbeat Stop] Reset session {str(session_id)[:8]}... to IDLE (via handle_stop)")
                return  # handle_stop already reset the session
            print(f"⚠️ [Heartbeat Stop] handle_stop returned success=False, falling back to manual reset")
        except Exception as exc:
            print(f"⚠️ [Heartbeat Stop] handle_stop failed ({exc}), falling back to manual reset")

        # Fallback: manual abort + reset if handle_stop fails
        try:
            aborted = abort_active_stream(str(session_id))
            if aborted:
                print(f"🛑 [Heartbeat Stop] Aborted active stream for session {str(session_id)[:8]}...")
        except Exception:
            pass
        sm.force_reset(session_id, "Heartbeat stopped — clearing in-flight session")
        print(f"♻️ [Heartbeat Stop] Reset session {str(session_id)[:8]}... to IDLE (fallback)")
    except Exception as exc:
        print(f"⚠️ [Heartbeat Stop] Failed to reset bound session: {exc}")
