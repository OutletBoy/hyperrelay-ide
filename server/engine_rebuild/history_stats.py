# Moved intact from server/engine/context_engine/history_stats.py
# (engineimports part c, Revision 2026-11-22 14:54 R1 / msg-008721).
# Import changes: runtime_history, history_models, raw_history -> server.engine_rebuild.*;
# reuses wheel_stats' CheckpointManager snapshot instead of importing server.engine.checkpoint_manager.
from __future__ import annotations

from typing import Any, Dict, Optional

from server.engine_rebuild.runtime_history import build_runtime_history, resolve_history_session
from server.engine_rebuild.history_models import HistoryBuildResult
from server.engine_rebuild.raw_history import load_raw_chat_history


def build_context_wheel_history_stats(
    *,
    project_root: str,
    relay_dir: str,
    chat_file: str,
    model_name: str,
    system_prompt_tokens: int,
    chats_dir: Optional[str] = None,
    workspace_dir: Optional[str] = None,
    active_file: Optional[str] = None,
    checkpoint_snapshot: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    session = resolve_history_session(
        chat_file=chat_file,
        project_root=project_root,
        relay_dir=relay_dir,
    )
    raw_history = load_raw_chat_history(
        chat_file,
        workspace_dir=workspace_dir,
        chats_dir=chats_dir,
        relay_dir=relay_dir,
    )
    history_result: HistoryBuildResult = build_runtime_history(
        chat_file=chat_file,
        project_root=project_root,
        relay_dir=relay_dir,
        model_name=model_name,
        system_prompt_tokens=system_prompt_tokens,
        chats_dir=chats_dir,
        workspace_dir=workspace_dir,
        active_file=active_file,
        session=session,
        raw_messages=raw_history,
        checkpoint_snapshot=checkpoint_snapshot,
    )

    snap = checkpoint_snapshot if isinstance(checkpoint_snapshot, dict) else {}
    checkpoint_count = int(snap.get("checkpoint_count", 0) or 0)
    checkpoint_message_count = snap.get("checkpoint_message_count")
    has_manifest = bool(snap.get("has_manifest", False))

    manifest_tokens = int(history_result.report.get("tier0_manifest_tokens", 0) or 0)
    visible_history_tokens = max(0, history_result.history_tokens - manifest_tokens)
    if isinstance(checkpoint_message_count, int) and checkpoint_message_count >= 0:
        messages_since_checkpoint = max(0, len(raw_history) - checkpoint_message_count)
    else:
        messages_since_checkpoint = len(raw_history)

    return {
        "history_result": history_result,
        "raw_history": raw_history,
        "raw_history_tokens": int(history_result.raw_history_tokens or 0),
        "visible_history_tokens": visible_history_tokens,
        "manifest_tokens": manifest_tokens,
        "messages_since_checkpoint": messages_since_checkpoint,
        "checkpoint_count": checkpoint_count,
        "has_manifest": has_manifest,
        "session": session,
    }
