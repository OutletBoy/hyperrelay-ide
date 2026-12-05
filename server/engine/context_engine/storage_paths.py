from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Optional

CHAT_STATE_FILENAME = "chat_state.json"
CONTEXT_INDEX_FILENAME = "context_index.sqlite"
REBUILD_LOG_DIRNAME = "rebuild_logs"


def compute_workspace_id(project_root: str, project_id: Optional[str] = None) -> str:
    explicit = str(project_id or "").strip()
    if explicit:
        return explicit
    return hashlib.md5(os.path.abspath(str(project_root or "")).encode("utf-8")).hexdigest()


def normalize_chat_file(chat_file: str) -> str:
    value = os.path.basename(str(chat_file or "").strip())
    if value and not value.endswith(".json"):
        value += ".json"
    return value or "default.json"


def compute_chat_runtime_id(workspace_id: str, chat_file: str) -> str:
    normalized_chat = normalize_chat_file(chat_file)
    payload = f"{workspace_id}:{normalized_chat}"
    return "chat_" + hashlib.sha1(payload.encode("utf-8")).hexdigest()[:20]


def resolve_context_engine_dir(
    *,
    project_root: str,
    relay_dir: str,
    project_id: Optional[str] = None,
) -> Path:
    workspace_id = compute_workspace_id(project_root, project_id)
    target = Path(relay_dir) / "workspaces" / workspace_id / "context-engine"
    target.mkdir(parents=True, exist_ok=True)
    return target


def resolve_context_index_path(
    *,
    project_root: str,
    relay_dir: str,
    project_id: Optional[str] = None,
) -> Path:
    return resolve_context_engine_dir(
        project_root=project_root,
        relay_dir=relay_dir,
        project_id=project_id,
    ) / CONTEXT_INDEX_FILENAME


def resolve_chat_state_path(
    *,
    project_root: str,
    relay_dir: str,
    project_id: Optional[str] = None,
) -> Path:
    return resolve_context_engine_dir(
        project_root=project_root,
        relay_dir=relay_dir,
        project_id=project_id,
    ) / CHAT_STATE_FILENAME


def resolve_rebuild_log_dir(
    *,
    project_root: str,
    relay_dir: str,
    project_id: Optional[str] = None,
) -> Path:
    target = resolve_context_engine_dir(
        project_root=project_root,
        relay_dir=relay_dir,
        project_id=project_id,
    ) / REBUILD_LOG_DIRNAME
    target.mkdir(parents=True, exist_ok=True)
    return target
