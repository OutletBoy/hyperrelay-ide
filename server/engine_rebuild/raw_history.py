# Moved intact from server/engine/context_engine/raw_history.py
# (engineimports part c, Revision 2026-11-22 14:54 R1 / msg-008721).
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from server.core.locks import FileLockManager


def normalize_chat_filename(chat_file: str) -> str:
    raw_value = str(chat_file or "").strip()
    if not raw_value:
        return "default.json"
    direct_candidate = Path(raw_value)
    if direct_candidate.is_absolute():
        return direct_candidate.name
    chat_name = os.path.basename(raw_value)
    if chat_name and not chat_name.endswith(".json"):
        chat_name += ".json"
    return chat_name or "default.json"


def resolve_chat_history_path(
    chat_file: str,
    *,
    workspace_dir: Optional[str] = None,
    chats_dir: Optional[str] = None,
    relay_dir: Optional[str] = None,
) -> Path:
    raw_value = str(chat_file or "").strip()
    direct_candidate = Path(raw_value) if raw_value else None
    if direct_candidate and (direct_candidate.is_absolute() or direct_candidate.exists()):
        return direct_candidate

    normalized = normalize_chat_filename(chat_file)
    fallback_path: Optional[Path] = None

    if workspace_dir:
        workspace_candidate = Path(workspace_dir) / "chats" / normalized
        fallback_path = workspace_candidate
        if workspace_candidate.exists():
            return workspace_candidate

    if chats_dir:
        chats_candidate = Path(chats_dir) / normalized
        fallback_path = chats_candidate
        if chats_candidate.exists():
            return chats_candidate

    if relay_dir:
        relay_candidate = Path(relay_dir) / "chats" / normalized
        fallback_path = relay_candidate
        if relay_candidate.exists():
            return relay_candidate

    return fallback_path or Path(normalized)


def load_raw_chat_history_with_path(
    chat_file: str,
    *,
    workspace_dir: Optional[str] = None,
    chats_dir: Optional[str] = None,
    relay_dir: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], Path]:
    chat_path = resolve_chat_history_path(
        chat_file,
        workspace_dir=workspace_dir,
        chats_dir=chats_dir,
        relay_dir=relay_dir,
    )
    if not chat_path.exists():
        return [], chat_path

    try:
        with FileLockManager.lock(str(chat_path)):
            with open(chat_path, "r", encoding="utf-8-sig") as f:
                raw = json.load(f)
    except Exception:
        return [], chat_path

    if not isinstance(raw, list):
        return [], chat_path
    return [msg for msg in raw if isinstance(msg, dict)], chat_path


def load_raw_chat_history(
    chat_file: str,
    *,
    workspace_dir: Optional[str] = None,
    chats_dir: Optional[str] = None,
    relay_dir: Optional[str] = None,
) -> List[Dict[str, Any]]:
    history, _ = load_raw_chat_history_with_path(
        chat_file,
        workspace_dir=workspace_dir,
        chats_dir=chats_dir,
        relay_dir=relay_dir,
    )
    return history
