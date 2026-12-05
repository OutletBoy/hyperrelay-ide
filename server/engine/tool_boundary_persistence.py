from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from uuid import UUID

from server.core.session_manager import get_session_manager
from server.engine.staging import StagingArea, get_staging_area


def _load_session(relay_dir: str = "./relay", session_id: str = ""):
    try:
        manager = get_session_manager(relay_dir)
        return manager, manager.get_session(UUID(str(session_id)))
    except Exception:
        return None, None


def get_durable_staging_area(
    relay_dir: str,
    session_id: str,
    project_root: Path,
    checkpoint_manager=None,
    session_memory=None,
    working_memory=None,
) -> StagingArea:
    _, session = _load_session(relay_dir, session_id)
    session_metadata = dict(getattr(session, "metadata", None) or {}) if session else None
    return get_staging_area(
        session_id=session_id,
        project_root=project_root,
        checkpoint_manager=checkpoint_manager,
        session_memory=session_memory,
        working_memory=working_memory,
        session_metadata=session_metadata,
    )


def persist_staging_snapshot(session_id: str, staging_area: Optional[StagingArea], relay_dir: str = "./relay") -> bool:
    if not relay_dir or not session_id or staging_area is None:
        return False
    manager, session = _load_session(relay_dir, session_id)
    if manager is None or session is None:
        return False
    metadata = dict(getattr(session, "metadata", None) or {})
    snapshot = staging_area.to_dict()
    if snapshot.get("changes"):
        metadata["staging"] = snapshot
    else:
        metadata.pop("staging", None)
    updated = session.model_copy(update={
        "metadata": metadata,
        "updated_at": datetime.now(),
    })
    manager.save_session(updated)
    return True


def persist_partial_turn_draft(
    route_handler,
    session_id: str,
    chat_file: str,
    response_parts: List[Dict[str, Any]],
    partial_reason: str = "tool_boundary",
    agent_id: Optional[str] = None,
    agent_name: Optional[str] = None,
) -> Tuple[Optional[str], Optional[List[Dict[str, Any]]]]:
    if not chat_file or not response_parts:
        return None, None
    session = route_handler.session_manager.get_session(UUID(str(session_id)))
    if not session:
        return None, None
    metadata = dict(getattr(session, "metadata", None) or {})
    message_id = metadata.get("turn_message_id")
    if not message_id:
        return None, None
    resolved_agent_id = agent_id or metadata.get("agent_id") or "unknown"
    resolved_agent_name = agent_name or resolved_agent_id
    return route_handler._save_ai_response_to_chat(
        chat_file=chat_file,
        response=list(response_parts),
        agent_id=resolved_agent_id,
        agent_name=resolved_agent_name,
        metadata={
            "partial": True,
            "partial_reason": partial_reason,
        },
        message_id=message_id,
    )
