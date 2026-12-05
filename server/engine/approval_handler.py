"""
Approval Handler
================
Handles tool approval and rejection requests.

Extracted from server.engine.routes in Phase A2 Step 2.
AgentRouteHandler.handle_approve and handle_reject delegate to these
module-level functions with identical names.

Public API:
    handle_approve(session_manager, session_id) -> dict
    handle_reject(session_manager, project_root, chats_dir, session_id,
                  reason="User rejected") -> dict
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from server.core import AgentState, SessionManager
from server.engine.tool_recall_builder import (
    _attach_recall_to_result,
    _build_tool_recall_fields,
)


def handle_approve(session_manager, session_id: str) -> Dict[str, Any]:
    """
    Handle tool approval request.

    Args:
        session_manager: Active SessionManager instance
        session_id: Session to approve pending tool for

    Returns:
        Status dict
    """
    try:
        # Convert string session_id to UUID (API receives strings, SessionManager uses UUIDs)
        from uuid import UUID as UUID_TYPE
        if isinstance(session_id, str):
            session_id = UUID_TYPE(session_id)

        session = session_manager.get_session(session_id)
        if not session:
            return {"success": False, "error": "Session not found"}

        if session.current_state != AgentState.TOOL_APPROVAL:
            return {"success": False, "error": "No tool pending approval"}

        # Update pending tool approval status
        if session.pending_tool:
            tool_copy = session.pending_tool.model_copy()
            tool_copy.requires_approval = False

            # Update session with approved tool
            updated = session.model_copy(update={
                "pending_tool": tool_copy,
                "updated_at": datetime.now()
            })
            session_manager.save_session(updated)

            # Transition to EXECUTING so loop picks it up immediately
            session_manager.transition_to(
                session_id,
                AgentState.EXECUTING,
                "Tool approved by user"
            )

        # Return BOTH 'status' (for index.html) and 'success' (for app.js)
        return {"status": "approved", "success": True, "message": "Tool approved"}

    except Exception as e:
        return {"status": "error", "success": False, "error": str(e)}


def handle_reject(
    session_manager,
    project_root: str,
    chats_dir: Path,
    session_id: str,
    reason: str = "User rejected",
) -> Dict[str, Any]:
    """
    Handle tool rejection request.

    Stores a synthetic ToolResult with the rejection reason, persists it
    to the chat JSON, and transitions to IDLE.  The LLM will see the
    rejection context on the next user-initiated message.

    Returns resume=False so the frontend does NOT attempt to re-open
    the SSE stream (which would race with the still-closing original
    stream and clobber shared AgentService state).

    Args:
        session_manager: Active SessionManager instance
        project_root: Project root path (str) for tool recall
        chats_dir: Relay chats directory (Path) for fallback chat file lookup
        session_id: Session to reject pending tool for
        reason: Reason for rejection

    Returns:
        Status dict with resume=False.
    """
    try:
        # Convert string session_id to UUID
        from uuid import UUID as UUID_TYPE
        if isinstance(session_id, str):
            session_id = UUID_TYPE(session_id)

        session = session_manager.get_session(session_id)
        if not session:
            return {"success": False, "error": "Session not found"}

        if session.current_state != AgentState.TOOL_APPROVAL:
            return {"success": False, "error": "No tool pending approval"}

        # Build a synthetic ToolResult so the model sees the rejection
        # in context and can try a different approach.
        from server.core.state_schema import ToolResult
        rejected_tool_name = session.pending_tool.tool if session.pending_tool else "unknown"
        rejected_tool_params = dict(session.pending_tool.params or {}) if session.pending_tool else {}
        rejection_result = ToolResult(
            tool=rejected_tool_name,
            success=False,
            output="",
            error=f"User rejected this tool call: {reason}. Try a different approach — "
                  f"prefer native tools (read_file, write_file, list_directory) over "
                  f"run_terminal when possible.",
            error_code="USER_REJECTED",
            retryable=True,
        )
        rejected_tool_id = session.pending_tool.id if session.pending_tool and hasattr(session.pending_tool, 'id') else None
        _rejection_recall_fields = _build_tool_recall_fields(
            tool_name=rejected_tool_name,
            params=rejected_tool_params,
            result=rejection_result,
            project_root=str(project_root),
            call_id=rejected_tool_id or f"rejected_{rejected_tool_name}",
            status="rejected",
        )
        rejection_result = _attach_recall_to_result(rejection_result, _rejection_recall_fields)

        # Store the rejection as last_tool_result (clears pending_tool)
        session_manager.set_tool_result(session_id, rejection_result)

        # Persist rejection to chat JSON so:
        # 1. LLM sees rejection in chat_history when resuming (retry context)
        # 2. Renderer can show "denied" badge instead of "completed"
        # 3. Rejection survives page refreshes
        try:
            chat_file = session_manager.get_chat_file_for_session(session_id)
            if chat_file:
                chat_path = Path(chat_file)
                if not chat_path.exists():
                    chat_path = chats_dir / chat_file
                if chat_path.exists():
                    with open(chat_path, 'r', encoding='utf-8') as f:
                        messages = json.load(f)
                    # Find the last assistant message and attach rejection
                    rejection_appended = False
                    for msg in reversed(messages):
                        if msg.get('role') == 'assistant' and isinstance(msg.get('content'), list):
                            # Try to find matching tool_use part (check both 'tool' and 'name' keys)
                            for part in msg['content']:
                                 if part.get('type') == 'tool_use' and (
                                     part.get('tool') == rejected_tool_name
                                     or part.get('name') == rejected_tool_name
                                 ):
                                     _persisted_rejection_part = {
                                         'type': 'tool_result',
                                         'tool_use_id': part.get('id', rejected_tool_id or ''),
                                         'content': f"User rejected this tool call: {reason}",
                                         'is_error': True,
                                         'artifacts': []
                                     }
                                     _persisted_rejection_part.update(_rejection_recall_fields)
                                     msg['content'].append(_persisted_rejection_part)
                                     rejection_appended = True
                                     break
                            # Fallback: no tool_use part found (e.g. content was only
                            # thought text).  Append a denial text part so the rejection
                            # is visible to both the LLM and the user after pollHistory
                            # re-renders from server data.
                            if not rejection_appended:
                                msg['content'].append({
                                    'type': 'text',
                                    'text': f"[Tool '{rejected_tool_name}' was denied by user: {reason}]"
                                })
                                rejection_appended = True
                            break
                    with open(chat_path, 'w', encoding='utf-8') as f:
                        json.dump(messages, f, indent=2, ensure_ascii=False)
                    if rejection_appended:
                        print(f"💾 [Routes] Persisted rejection for '{rejected_tool_name}' to {chat_path.name}")
                    else:
                        print(f"⚠️ [Routes] No assistant message found to attach rejection for '{rejected_tool_name}'")
        except Exception as persist_err:
            print(f"⚠️ [Routes] Failed to persist rejection to chat (non-fatal): {persist_err}")

        # Transition to THINKING so the loop resumes and the LLM can
        # respond to the rejection (e.g. suggest an alternative approach).
        # The frontend ownership-guard in AgentService.sendMessage (myController)
        # prevents the old stream's finally{} from clobbering the new stream,
        # and the _approvalReceived flag prevents the phantom onDone.
        try:
            session_manager.transition_to(
                session_id,
                AgentState.THINKING,
                f"Tool rejected by user: {reason}"
            )
        except Exception:
            pass  # Already in a valid terminal state
        print(f"🚫 [Routes] Tool '{rejected_tool_name}' rejected: {reason} → THINKING (resume)")
        return {
            "status": "rejected",
            "success": True,
            "resume": True,
            "message": f"Tool rejected: {reason}.",
        }

    except Exception as e:
        return {"status": "error", "success": False, "error": str(e)}
