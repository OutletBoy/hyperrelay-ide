from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional, TYPE_CHECKING

from server.core import get_session_manager, AgentState
from server.engine.providers.stream_registry import abort_active_stream

if TYPE_CHECKING:
    from server.core.state_schema import SessionSnapshot
    from .heartbeat_service import HeartbeatService


_PREEMPT_METADATA_KEYS = (
    "heartbeat_preempt_requested",
    "heartbeat_preempt_reason",
    "heartbeat_resume_after_user_turn",
    "heartbeat_preempt_message_id",
)

# Additional V2-specific metadata keys stamped during preemption
_V2_METADATA_KEYS = (
    *_PREEMPT_METADATA_KEYS,
    "heartbeat_v2",
    "heartbeat_runtime_session_id",
)


def request_user_preemption(
    service: "HeartbeatService",
    *,
    agent_id: str,
    chat_file: str,
    message_id: str,
    reason: str = "user_message",
) -> Optional[Dict[str, Any]]:
    # V2 heartbeat: pause + stamp chat session metadata
    v2 = service._get_v2_heartbeat(agent_id, chat_file)
    if v2 is not None and v2.is_running():
        v2.pause()
        # Stamp metadata so handle_chat() finally block can auto-resume
        normalized_chat = service._normalize_chat_file(chat_file)
        chat_session = _resolve_bound_chat_session(service, task_id="", chat_file=normalized_chat)
        if chat_session is not None:
            merged_metadata = dict(chat_session.metadata or {})
            merged_metadata.update({
                "heartbeat_preempt_requested": True,
                "heartbeat_preempt_reason": reason,
                "heartbeat_resume_after_user_turn": True,
                "heartbeat_preempt_message_id": str(message_id or ""),
                "heartbeat_runtime_session_id": v2._session_id,
                "heartbeat_v2": True,
            })
            _save_chat_session(service, chat_session, merged_metadata)
        return {"v2": True, "paused": True, "agent_id": agent_id, "chat_file": chat_file}

    # No V2 heartbeat running for this agent/chat
    return None


def resume_after_user_turn(
    service: "HeartbeatService",
    *,
    chat_file: str,
) -> Optional[Dict[str, Any]]:
    # V2 heartbeat: check metadata for V2 discriminator + session_id match
    normalized_chat = service._normalize_chat_file(chat_file)
    chat_session = _resolve_bound_chat_session(service, task_id="", chat_file=normalized_chat)
    if chat_session is not None:
        metadata = dict(chat_session.metadata or {})
        if metadata.get("heartbeat_v2") and metadata.get("heartbeat_resume_after_user_turn"):
            session_id = str(metadata.get("heartbeat_runtime_session_id") or "")
            # BUG-4 FIX: snapshot dict to avoid RuntimeError if concurrent stop modifies it
            for key, hb in list(service._heartbeats_v2.items()):
                if hb.is_paused() and hb._session_id == session_id:
                    hb.resume()
                    # Clear preemption metadata
                    for mk in _V2_METADATA_KEYS:
                        metadata.pop(mk, None)
                    _save_chat_session(service, chat_session, metadata)
                    return {"v2": True, "resumed": True, "chat_file": chat_file}
            # Fallback: no session_id match — resume any paused V2 on this chat
            for key, hb in list(service._heartbeats_v2.items()):
                if hb.is_paused() and hb._chat_file == normalized_chat:
                    hb.resume()
                    for mk in _V2_METADATA_KEYS:
                        metadata.pop(mk, None)
                    _save_chat_session(service, chat_session, metadata)
                    return {"v2": True, "resumed": True, "chat_file": chat_file}

    # No V2 heartbeat to resume
    return None


def force_stop_runtime(
    service: "HeartbeatService",
    *,
    agent_id: str,
    chat_file: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    # V2 heartbeat: stop directly if running
    v2 = service._get_v2_heartbeat(agent_id, chat_file)
    if v2 is not None:
        result = service._stop_v2(agent_id, chat_file)
        # Clear any preemption metadata from the chat session
        normalized_chat_v2 = service._normalize_chat_file(chat_file)
        chat_session = _resolve_bound_chat_session(service, task_id="", chat_file=normalized_chat_v2)
        if chat_session is not None:
            metadata = dict(chat_session.metadata or {})
            changed = False
            for mk in _V2_METADATA_KEYS:
                if mk in metadata:
                    metadata.pop(mk)
                    changed = True
            if changed:
                _save_chat_session(service, chat_session, metadata)

        # NOTE: Session abort + reset + partial save is handled by the
        # route-level _reset_bound_session() which calls handle_stop().
        # Do NOT call _abort_and_reset_session() here — it would reset the
        # session to IDLE before _reset_bound_session runs, causing the
        # IDLE guard to skip the partial response save (BUG-12 fix).
        return result

    # No V2 heartbeat running for this agent
    return service.stop(agent_id, chat_file=chat_file)


def _resolve_bound_chat_session(
    service: "HeartbeatService",
    *,
    task_id: str,
    chat_file: str,
) -> Optional["SessionSnapshot"]:
    session_manager = get_session_manager(service.relay_dir)
    chat_session_id = session_manager.get_session_id_for_chat(chat_file, service.project_root)
    if chat_session_id is None:
        return None
    return session_manager.get_session(chat_session_id)


def _save_chat_session(service: "HeartbeatService", chat_session: "SessionSnapshot", metadata: Dict[str, Any]) -> None:
    session_manager = get_session_manager(service.relay_dir)
    updated_session = chat_session.model_copy(
        update={
            "metadata": metadata,
            "updated_at": datetime.now(),
        }
    )
    session_manager.save_session(updated_session)


def _abort_and_reset_session(
    service: "HeartbeatService",
    chat_file: Optional[str],
) -> None:
    """Abort active LLM stream and force-reset the agentic session to IDLE.

    Called after the heartbeat daemon is stopped so the next user prompt
    does not accidentally resume the stale heartbeat execution context.
    """
    if not chat_file:
        return
    try:
        normalized = service._normalize_chat_file(chat_file)
        sm = get_session_manager(service.relay_dir)
        sid = sm.get_session_id_for_chat(normalized, service.project_root)
        if sid is None:
            return
        session = sm.get_session(sid)
        if session is None or session.current_state == AgentState.IDLE:
            return

        # Kill the in-flight LLM HTTP stream (if any)
        try:
            aborted = abort_active_stream(str(sid))
            if aborted:
                print(f"🛑 [Heartbeat runtime_control] Aborted active stream for session {str(sid)[:8]}...")
        except Exception:
            pass

        # Force session to IDLE
        sm.force_reset(sid, "Heartbeat force_stop — clearing in-flight session")
        print(f"♻️ [Heartbeat runtime_control] Reset session {str(sid)[:8]}... to IDLE")
    except Exception as exc:
        print(f"⚠️ [Heartbeat runtime_control] _abort_and_reset_session failed: {exc}")
