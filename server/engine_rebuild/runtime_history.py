# Moved intact from server/engine/context_engine/runtime_history.py
# (engineimports part c, Revision 2026-11-22 14:54 R1 / msg-008721).
# Import changes: history_builder, history_models, raw_history, wheel_tokens -> server.engine_rebuild.*;
# accepts wheel_stats' CheckpointManager snapshot instead of importing server.engine.checkpoint_manager.
from __future__ import annotations

from typing import Any, Dict, List, Optional

from server.core import SessionSnapshot, get_session_manager
from server.engine_rebuild.history_builder import DEFAULT_OUTPUT_RESERVE_TOKENS, build_history, extract_working_set_paths
from server.engine_rebuild.history_models import HistoryBuildRequest, HistoryBuildResult
from server.engine_rebuild.raw_history import load_raw_chat_history
from server.engine_rebuild.wheel_tokens import estimate_tokens, get_token_limit


def resolve_history_session(
    *,
    chat_file: str,
    project_root: str,
    relay_dir: str,
    session: Optional[SessionSnapshot] = None,
) -> Optional[SessionSnapshot]:
    if session is not None:
        return session
    try:
        session_manager = get_session_manager(relay_dir)
        # Read-only peek: never call get_or_create_session_for_chat() here
        # because that method force-resets THINKING sessions to IDLE,
        # which kills a live LLM stream when /api/context/stats fires
        # mid-response.  The live chat path in routes.py always passes
        # `session` explicitly, so this fallback only runs for read-only
        # callers (Context Wheel, etc.).
        sid = session_manager.get_session_id_for_chat(chat_file, project_root)
        if sid is not None:
            return session_manager.get_session(sid)
        return None
    except Exception:
        return None


def build_runtime_history(
    *,
    chat_file: str,
    project_root: str,
    relay_dir: str,
    model_name: str,
    system_prompt_tokens: int,
    chats_dir: Optional[str] = None,
    workspace_dir: Optional[str] = None,
    active_file: Optional[str] = None,
    session: Optional[SessionSnapshot] = None,
    raw_messages: Optional[List[Dict[str, Any]]] = None,
    output_reserve_tokens: int = DEFAULT_OUTPUT_RESERVE_TOKENS,
    checkpoint_snapshot: Optional[Dict[str, Any]] = None,
) -> HistoryBuildResult:
    chat_name = chat_file or "default.json"
    if isinstance(raw_messages, list):
        raw_history = [msg for msg in raw_messages if isinstance(msg, dict)]
    else:
        raw_history = load_raw_chat_history(
            chat_name,
            workspace_dir=workspace_dir,
            chats_dir=chats_dir,
            relay_dir=relay_dir,
        )

    resolved_session = resolve_history_session(
        chat_file=chat_name,
        project_root=project_root,
        relay_dir=relay_dir,
        session=session,
    )

    manifest_text = ""
    manifest_tokens = 0
    checkpoint_message_count = None
    if isinstance(checkpoint_snapshot, dict):
        manifest_text = checkpoint_snapshot.get("manifest_text") or ""
        if manifest_text:
            manifest_tokens = estimate_tokens(manifest_text)
        checkpoint_count = checkpoint_snapshot.get("checkpoint_message_count")
        if isinstance(checkpoint_count, int) and checkpoint_count >= 0:
            checkpoint_message_count = checkpoint_count

    code_tracker_state = getattr(resolved_session, "code_tracker_state", None) if resolved_session else None
    effective_active_file = active_file or getattr(resolved_session, "active_file", None) or ""
    working_set_paths = extract_working_set_paths(code_tracker_state)

    return build_history(HistoryBuildRequest(
        raw_messages=raw_history,
        model_limit=get_token_limit(model_name, relay_dir=relay_dir),
        system_prompt_tokens=system_prompt_tokens,
        output_reserve_tokens=output_reserve_tokens,
        manifest_text=manifest_text,
        manifest_tokens=manifest_tokens,
        working_set_paths=working_set_paths,
        active_file=effective_active_file,
        checkpoint_message_count=checkpoint_message_count,
    ))
