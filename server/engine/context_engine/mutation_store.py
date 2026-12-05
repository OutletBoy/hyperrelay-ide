from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional

from server.core.locks import FileLockManager
from server.engine.context_engine.mutation_tombstones import MutationTombstone, MutationWriteResult
from server.engine.context_engine.storage_paths import normalize_chat_file as _normalize_chat_file
from server.engine.context_engine.storage_paths import resolve_chat_state_path as _resolve_chat_state_path


def resolve_chat_state_path(
    *,
    project_root: str,
    relay_dir: str,
    project_id: Optional[str] = None,
) -> Path:
    return _resolve_chat_state_path(
        project_root=project_root,
        relay_dir=relay_dir,
        project_id=project_id,
    )


def _load_state(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {"chats": {}}
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            payload = json.load(f)
    except Exception:
        return {"chats": {}}
    if not isinstance(payload, dict):
        return {"chats": {}}
    chats = payload.get("chats")
    if not isinstance(chats, dict):
        payload["chats"] = {}
    return payload


def _write_state(path: Path, payload: Dict[str, Any]) -> None:
    temp_path = path.with_suffix(path.suffix + ".tmp")
    with open(temp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    temp_path.replace(path)


def _normalize_chat_entry(chat_entry: Any) -> Dict[str, Any]:
    if not isinstance(chat_entry, dict):
        return {}
    normalized = dict(chat_entry)
    if not isinstance(normalized.get("mutation_tombstones"), list):
        normalized["mutation_tombstones"] = []
    if not isinstance(normalized.get("index_state"), dict):
        normalized["index_state"] = {}
    normalized["message_revision_hash"] = str(normalized.get("message_revision_hash") or "")
    return normalized


def append_mutation_tombstone(
    *,
    project_root: str,
    relay_dir: str,
    chat_file: str,
    tombstone: MutationTombstone,
    message_revision_hash: str = "",
    project_id: Optional[str] = None,
) -> MutationWriteResult:
    state_path = resolve_chat_state_path(
        project_root=project_root,
        relay_dir=relay_dir,
        project_id=project_id,
    )
    normalized_chat = _normalize_chat_file(chat_file)
    persisted = False
    persisted_to_sqlite = False
    sqlite_entry_ids = ()
    with FileLockManager.lock(str(state_path)):
        payload = _load_state(state_path)
        chats = payload.setdefault("chats", {})
        chat_entry = _normalize_chat_entry(chats.setdefault(normalized_chat, {}))
        chats[normalized_chat] = chat_entry
        tombstones = chat_entry.setdefault("mutation_tombstones", [])
        serialized = tombstone.to_dict()
        existing_idx = None
        for idx, item in enumerate(tombstones):
            if isinstance(item, dict) and item.get("tombstone_id") == tombstone.tombstone_id:
                existing_idx = idx
                break
        if existing_idx is None:
            tombstones.append(serialized)
        else:
            tombstones[existing_idx] = serialized
        if message_revision_hash:
            chat_entry["message_revision_hash"] = str(message_revision_hash)
        _write_state(state_path, payload)
        persisted = True
    try:
        from server.engine.context_engine.search_runtime import mirror_mutation_tombstone

        sqlite_entry_ids = mirror_mutation_tombstone(
            project_root=project_root,
            relay_dir=relay_dir,
            chat_file=normalized_chat,
            tombstone=tombstone,
            message_revision_hash=message_revision_hash,
            project_id=project_id,
        )
        persisted_to_sqlite = bool(sqlite_entry_ids)
    except Exception:
        sqlite_entry_ids = ()
        persisted_to_sqlite = False
    return MutationWriteResult(
        persisted_to_metadata=persisted,
        persisted_to_sqlite=persisted_to_sqlite,
        metadata_path=str(state_path),
        sqlite_entry_ids=sqlite_entry_ids,
    )


def load_chat_context_state(
    *,
    project_root: str,
    relay_dir: str,
    chat_file: str,
    project_id: Optional[str] = None,
) -> Dict[str, Any]:
    state_path = resolve_chat_state_path(
        project_root=project_root,
        relay_dir=relay_dir,
        project_id=project_id,
    )
    normalized_chat = _normalize_chat_file(chat_file)
    with FileLockManager.lock(str(state_path)):
        payload = _load_state(state_path)
    chats = payload.get("chats") or {}
    chat_entry = _normalize_chat_entry(chats.get(normalized_chat))
    tombstones = []
    for item in chat_entry.get("mutation_tombstones", []) or []:
        if not isinstance(item, dict):
            continue
        try:
            tombstones.append(MutationTombstone.from_dict(item))
        except Exception:
            continue
    return {
        "message_revision_hash": str(chat_entry.get("message_revision_hash") or ""),
        "mutation_tombstones": tuple(tombstones),
        "index_state": dict(chat_entry.get("index_state") or {}),
        "metadata_path": str(state_path),
    }


def update_chat_index_state(
    *,
    project_root: str,
    relay_dir: str,
    chat_file: str,
    index_state: Dict[str, Any],
    project_id: Optional[str] = None,
) -> str:
    state_path = resolve_chat_state_path(
        project_root=project_root,
        relay_dir=relay_dir,
        project_id=project_id,
    )
    normalized_chat = _normalize_chat_file(chat_file)
    with FileLockManager.lock(str(state_path)):
        payload = _load_state(state_path)
        chats = payload.setdefault("chats", {})
        chat_entry = _normalize_chat_entry(chats.setdefault(normalized_chat, {}))
        chat_entry["index_state"] = dict(index_state or {})
        chats[normalized_chat] = chat_entry
        _write_state(state_path, payload)
    return str(state_path)


def load_chat_mutation_state(
    *,
    project_root: str,
    relay_dir: str,
    chat_file: str,
    project_id: Optional[str] = None,
) -> Dict[str, Any]:
    state_path = resolve_chat_state_path(
        project_root=project_root,
        relay_dir=relay_dir,
        project_id=project_id,
    )
    normalized_chat = _normalize_chat_file(chat_file)
    context_state = load_chat_context_state(
        project_root=project_root,
        relay_dir=relay_dir,
        chat_file=normalized_chat,
        project_id=project_id,
    )
    return {
        "message_revision_hash": str(context_state.get("message_revision_hash") or ""),
        "mutation_tombstones": tuple(context_state.get("mutation_tombstones") or ()),
        "metadata_path": str(state_path),
    }


def load_mutation_tombstones(
    *,
    project_root: str,
    relay_dir: str,
    chat_file: str,
    project_id: Optional[str] = None,
):
    state = load_chat_mutation_state(
        project_root=project_root,
        relay_dir=relay_dir,
        chat_file=chat_file,
        project_id=project_id,
    )
    return tuple(state["mutation_tombstones"])
