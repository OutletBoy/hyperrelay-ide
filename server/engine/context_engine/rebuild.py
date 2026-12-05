from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Dict, List, Optional

from server.engine.context_engine.entry_builders import build_entries_for_message, build_tombstone_entry
from server.engine.context_engine.freshness import synthesize_file_observation_entries_for_entries
from server.engine.context_engine.index_models import INDEX_SCHEMA_VERSION, RebuildResult
from server.engine.context_engine.index_store import replace_chat_entries
from server.engine.context_engine.mission_tracker import synthesize_mission_entries_for_entries
from server.engine.context_engine.mutation_store import load_chat_context_state, update_chat_index_state
from server.engine.context_engine.outcome_memory import synthesize_outcome_entries_for_entries
from server.engine.context_engine.raw_history import load_raw_chat_history_with_path
from server.engine.context_engine.storage_paths import (
    compute_chat_runtime_id,
    compute_workspace_id,
    normalize_chat_file,
    resolve_context_index_path,
)
from server.engine.context_engine.turn_ledger import build_turn_ledger


def compute_history_hash(raw_messages: List[Dict[str, object]]) -> str:
    payload = json.dumps(raw_messages, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_history_snapshot(raw_messages: List[Dict[str, object]]) -> Dict[str, object]:
    history_payload = compute_history_hash(raw_messages)
    return {
        "schema_version": INDEX_SCHEMA_VERSION,
        "message_count": len(raw_messages),
        "history_hash": history_payload,
    }


def chat_requires_rebuild(
    *,
    project_root: str,
    relay_dir: str,
    chat_file: str,
    workspace_dir: Optional[str] = None,
    chats_dir: Optional[str] = None,
    project_id: Optional[str] = None,
) -> bool:
    normalized_chat = normalize_chat_file(chat_file)
    raw_messages, _ = load_raw_chat_history_with_path(
        normalized_chat,
        workspace_dir=workspace_dir,
        chats_dir=chats_dir,
        relay_dir=relay_dir,
    )
    snapshot = build_history_snapshot(raw_messages)
    state = load_chat_context_state(
        project_root=project_root,
        relay_dir=relay_dir,
        chat_file=normalized_chat,
        project_id=project_id,
    )
    index_state = state.get("index_state") if isinstance(state.get("index_state"), dict) else {}
    if not index_state:
        return True
    if int(index_state.get("schema_version") or 0) != INDEX_SCHEMA_VERSION:
        return True
    if int(index_state.get("message_count") or -1) != int(snapshot["message_count"]):
        return True
    return str(index_state.get("history_hash") or "") != str(snapshot["history_hash"])


def rebuild_chat_index(
    *,
    project_root: str,
    relay_dir: str,
    chat_file: str,
    workspace_dir: Optional[str] = None,
    chats_dir: Optional[str] = None,
    project_id: Optional[str] = None,
) -> RebuildResult:
    normalized_chat = normalize_chat_file(chat_file)
    workspace_id = compute_workspace_id(project_root, project_id)
    chat_runtime_id = compute_chat_runtime_id(workspace_id, normalized_chat)
    sqlite_path = resolve_context_index_path(
        project_root=project_root,
        relay_dir=relay_dir,
        project_id=project_id,
    )
    raw_messages, chat_path = load_raw_chat_history_with_path(
        normalized_chat,
        workspace_dir=workspace_dir,
        chats_dir=chats_dir,
        relay_dir=relay_dir,
    )

    turn_map = _build_message_turn_map(raw_messages)
    entries = []
    for index, message in enumerate(raw_messages):
        entries.extend(
            build_entries_for_message(
                workspace_id=workspace_id,
                chat_file=normalized_chat,
                message=message,
                effective_turn_id=turn_map.get(index),
            )
        )

    context_state = load_chat_context_state(
        project_root=project_root,
        relay_dir=relay_dir,
        chat_file=normalized_chat,
        project_id=project_id,
    )
    tombstone_entries = []
    for tombstone in context_state.get("mutation_tombstones") or ():
        tombstone_entries.append(
            build_tombstone_entry(
                workspace_id=workspace_id,
                chat_file=normalized_chat,
                tombstone=tombstone,
            )
        )
    outcome_entries = list(synthesize_outcome_entries_for_entries(tuple(entries + tombstone_entries)))
    observation_entries = list(synthesize_file_observation_entries_for_entries(tuple(entries), project_root=project_root))
    mission_entries = list(synthesize_mission_entries_for_entries(tuple(entries)))
    all_entries = tuple(entries + tombstone_entries + outcome_entries + observation_entries + mission_entries)
    replace_chat_entries(
        project_root=project_root,
        relay_dir=relay_dir,
        chat_runtime_id=chat_runtime_id,
        entries=all_entries,
        project_id=project_id,
    )

    snapshot = build_history_snapshot(raw_messages)
    index_state = {
        **snapshot,
        "rebuilt_at": datetime.now(timezone.utc).isoformat(),
        "chat_file": normalized_chat,
        "chat_path": str(chat_path),
        "sqlite_path": str(sqlite_path),
        "entry_count": len(all_entries),
        "tombstone_entry_count": len(tombstone_entries),
    }
    update_chat_index_state(
        project_root=project_root,
        relay_dir=relay_dir,
        chat_file=normalized_chat,
        index_state=index_state,
        project_id=project_id,
    )
    return RebuildResult(
        workspace_id=workspace_id,
        chat_runtime_id=chat_runtime_id,
        chat_file=normalized_chat,
        sqlite_path=str(sqlite_path),
        message_count=len(raw_messages),
        message_entry_count=len(entries),
        tombstone_entry_count=len(tombstone_entries),
        history_hash=str(snapshot["history_hash"]),
    )


def _build_message_turn_map(raw_messages: List[Dict[str, object]]) -> Dict[int, int]:
    ledger = build_turn_ledger(raw_messages)
    mapping: Dict[int, int] = {}
    for turn in ledger:
        for message_index in turn.message_indexes:
            mapping[int(message_index)] = int(turn.turn_id)
    return mapping
