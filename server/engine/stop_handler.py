"""
Stop Handler
============
Handles stop requests — persists partial streaming content and resets
the session to IDLE.

Extracted from server.engine.routes in Phase A2 Step 2.
AgentRouteHandler.handle_stop delegates to handle_stop() here.

Public API:
    handle_stop(session_manager, persister, agent_manager,
                session_id, stop_reason="user_stop", skip_persist=False) -> dict
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Dict, Optional

from server.core import AgentState
from server.engine.llm_bridge import abort_active_stream, get_xai_partial_snapshot
from server.engine.stream_accumulator import (
    clear_streaming_accumulator,
    get_streaming_accumulator,
)


def handle_stop(
    session_manager,
    persister,
    agent_manager,
    session_id: str,
    stop_reason: str = "user_stop",
    skip_persist: bool = False,
) -> Dict[str, Any]:
    """
    Handle stop request.

    Args:
        session_manager: Active SessionManager instance
        persister: ChatPersister instance for partial response persistence
        agent_manager: AgentManager instance for agent name lookup
        session_id: Session to stop
        stop_reason: Why the session is being stopped
        skip_persist: If True, skip partial-response persistence (used by
                      heartbeat silent-noop beats that should not produce
                      a visible chat row).

    Returns:
        Status dict
    """
    try:
        if not session_id:
            return {"success": False, "error": "Missing session_id"}
        from uuid import UUID as UUID_TYPE
        if isinstance(session_id, str):
            session_uuid = UUID_TYPE(session_id)
        else:
            session_uuid = session_id

        session = session_manager.get_session(session_uuid)
        if not session:
            return {"success": False, "error": "Session not found"}
        try:
            meta = getattr(session, 'metadata', None) or {}
            if meta.get('stop_requested') is not True:
                meta = dict(meta)
                meta['stop_requested'] = True
                session = session.model_copy(update={
                    "metadata": meta,
                    "updated_at": datetime.now(),
                })
                session_manager.save_session(session)
        except Exception:
            pass
        aborted_provider_stream = False
        try:
            # PHASE 39: Use provider-agnostic abort (covers ALL providers)
            aborted_provider_stream = abort_active_stream(str(session_uuid))
        except Exception:
            aborted_provider_stream = False

        persisted_partial = False
        stop_message_id = None
        try:
            sess_for_save = session_manager.get_session(session_uuid)
            meta_for_save = getattr(sess_for_save, 'metadata', None) or {}
            if meta_for_save.get('stop_persisted') is not True and not skip_persist:
                chat_file_key = None
                try:
                    chat_file_key = session_manager.get_chat_file_for_session(session_uuid)
                except Exception:
                    chat_file_key = None

                chat_file = None
                agent_id_hint = None
                if isinstance(chat_file_key, str) and chat_file_key:
                    if '::' in chat_file_key:
                        chat_file, agent_id_hint = chat_file_key.split('::', 1)
                    else:
                        chat_file = chat_file_key

                response_to_save = None

                # ════════════════════════════════════════════════════════════════
                # STOP PERSISTENCE FIX: Try provider-agnostic accumulator FIRST
                # This captures streaming content from ALL providers (Gemini,
                # DeepSeek, OpenAI, Claude, XAI) - not just XAI.
                # ════════════════════════════════════════════════════════════════
                snap_parts = None

                # 1. Try the new provider-agnostic accumulator (works for ALL LLMs)
                try:
                    snap_parts = get_streaming_accumulator(str(session_uuid))
                    if snap_parts:
                        print(f"🛑 [Stop] Got {len(snap_parts)} content parts from streaming accumulator")
                except Exception:
                    snap_parts = None

                # 2. Fallback to XAI-specific snapshot (legacy, for Grok only)
                if not snap_parts:
                    try:
                        snap = get_xai_partial_snapshot(str(session_uuid))
                        if isinstance(snap, dict):
                            snap_parts = snap.get('content_parts')
                            if snap_parts:
                                print(f"🛑 [Stop] Got {len(snap_parts)} content parts from XAI snapshot")
                            elif snap.get('text'):
                                snap_parts = [{'type': 'text', 'text': snap.get('text')}]
                                print(f"🛑 [Stop] Got text content from XAI snapshot")
                    except Exception:
                        pass

                    # Retry XAI snapshot a few times if needed
                    if not snap_parts:
                        try:
                            for _ in range(6):
                                time.sleep(0.05)
                                snap = get_xai_partial_snapshot(str(session_uuid))
                                if isinstance(snap, dict):
                                    snap_parts = snap.get('content_parts')
                                    if not snap_parts and snap.get('text'):
                                        snap_parts = [{'type': 'text', 'text': snap.get('text')}]
                                    if snap_parts:
                                        break
                        except Exception:
                            pass

                # 3. Get any existing session.last_response as base
                last_resp = getattr(sess_for_save, 'last_response', None)
                base_parts = None
                if isinstance(last_resp, list) and len(last_resp) > 0:
                    base_parts = list(last_resp)
                elif isinstance(last_resp, str) and last_resp.strip():
                    base_parts = [{"type": "text", "text": last_resp}]

                # 4. Prefer snapshot parts (authoritative stream view). Only fallback to session.last_response
                # if we have no snapshot available.
                if isinstance(snap_parts, list) and len(snap_parts) > 0:
                    response_to_save = list(snap_parts)
                elif isinstance(base_parts, list) and len(base_parts) > 0:
                    response_to_save = base_parts

                # PHASE 39: Clean up _streaming markers from content parts
                # When stop happens mid-thought or mid-tool, these internal
                # markers remain and should not be persisted to chat history.
                if isinstance(response_to_save, list):
                    for part in response_to_save:
                        if isinstance(part, dict):
                            part.pop('_streaming', None)

                try:
                    pending = getattr(sess_for_save, 'pending_tool', None)
                    if pending and getattr(pending, 'id', None) and getattr(pending, 'tool', None):
                        if not isinstance(response_to_save, list):
                            response_to_save = []
                        has_pending = any(
                            isinstance(p, dict) and p.get('type') == 'tool_use' and p.get('id') == pending.id
                            for p in response_to_save
                        )
                        if not has_pending:
                            response_to_save.append({
                                "type": "tool_use",
                                "id": pending.id,
                                "tool": pending.tool,
                                "params": getattr(pending, 'params', None) or {},
                            })
                except Exception:
                    pass

                try:
                    if isinstance(response_to_save, list):
                        session_state = sess_for_save.current_state.value if sess_for_save else ""
                        pending_tool_id = sess_for_save.pending_tool.id if (sess_for_save and sess_for_save.pending_tool) else None
                        response_to_save = persister.canonicalize_tool_events(
                            response_to_save,
                            session_state=session_state,
                            pending_tool_id=pending_tool_id,
                            preserve_orphans=True,
                        )
                except Exception:
                    pass

                agent_id = None
                agent_name = None
                try:
                    sess_meta = getattr(sess_for_save, 'metadata', None) or {}
                    agent_id = sess_meta.get('agent_id')
                except Exception:
                    agent_id = None
                message_id_override = None
                try:
                    sess_meta = getattr(sess_for_save, 'metadata', None) or {}
                    message_id_override = sess_meta.get('turn_message_id')
                except Exception:
                    message_id_override = None
                if not agent_id:
                    agent_id = agent_id_hint or "unknown"

                agent_name = agent_id
                try:
                    agent_cfg = agent_manager.get_agent(agent_id)
                    if agent_cfg and agent_cfg.get('name'):
                        agent_name = agent_cfg.get('name')
                except Exception:
                    pass

                # Heartbeat work-beat canonicalization: deduplicate
                # HEARTBEAT_OK sentinels and collapse adjacent text parts
                # so the chat row is clean and non-repetitive.
                if stop_reason == "heartbeat_ok" and isinstance(response_to_save, list):
                    try:
                        from server.engine.heartbeat.response_canonicalizer import (
                            canonicalize_heartbeat_response,
                        )
                        _pre_count = len(response_to_save)
                        response_to_save = canonicalize_heartbeat_response(response_to_save)
                        print(
                            f"🧹 [Heartbeat] Canonicalized stop response: "
                            f"{_pre_count} parts → {len(response_to_save)} parts"
                        )
                    except Exception as _canon_err:
                        print(f"⚠️ [Heartbeat] Canonicalization failed (non-fatal): {_canon_err}")

                if chat_file and response_to_save:
                    stop_message_id, _ = persister.save_ai_response_to_chat(
                        chat_file=chat_file,
                        response=response_to_save,
                        agent_id=agent_id,
                        agent_name=agent_name or agent_id,
                        metadata={
                            "partial": True,
                            "stop_reason": stop_reason,
                            "stopped_by_user": (stop_reason == "user_stop"),
                            "stopped_session_id": str(session_uuid),
                        },
                        message_id=message_id_override,
                    )
                    if stop_message_id:
                        persisted_partial = True

                        # STOP PERSISTENCE FIX: Clean up accumulator after successful persist
                        try:
                            clear_streaming_accumulator(str(session_uuid))
                            print(f"🧹 [Stop] Cleared streaming accumulator for session {session_uuid}")
                        except Exception:
                            pass

                        meta_for_save = dict(meta_for_save)
                        meta_for_save['stop_persisted'] = True
                        meta_for_save['stop_message_id'] = stop_message_id
                        sess_for_save = sess_for_save.model_copy(update={
                            "metadata": meta_for_save,
                            "updated_at": datetime.now(),
                        })
                        session_manager.save_session(sess_for_save)
        except Exception:
            persisted_partial = False
        try:
            session_manager.force_reset(session_uuid, "User requested stop")
        except Exception:
            # Best-effort fallback to validated transition
            try:
                session_manager.transition_to(
                    session_uuid,
                    AgentState.IDLE,
                    "User requested stop"
                )
            except Exception:
                pass

        return {
            "success": True,
            "message": "Session stopped",
            "aborted_provider_stream": aborted_provider_stream,
            "persisted_partial": persisted_partial,
            "stop_message_id": stop_message_id,
        }

    except Exception as e:
        return {"success": False, "error": str(e)}
