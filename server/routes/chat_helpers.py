"""
T7.2 Phase 6 — Chat Helper Functions

Shared utilities used by chat.py and chat_mutations.py.
Extracted from server.py to avoid duplication.
"""

import hashlib
import json
import os
import re
import shutil
import time

from server.routes.shared_state import state
from server.core.chat_io import load_chat_messages, save_chat_messages


# ─── File Utilities ───────────────────────────────────────────────

def init_json_file(filepath, default_content):
    """Create a JSON file with default content if it does not exist.

    Chat-file creates (``default_content`` is a list) route through the
    ``chat_io`` chokepoint so the on-disk shape is owned by chat_io (the S1b
    mint-on-create hook site; byte-equivalent bare ``[]`` today). A non-list
    ``default_content`` (no current caller) keeps the raw JSON primitive.
    """
    if os.path.exists(filepath):
        return
    if isinstance(default_content, list):
        save_chat_messages(filepath, None, default_content)
    else:
        with open(filepath, 'w', encoding='utf-8') as f:
            json.dump(default_content, f, indent=2)


def normalize_chat_filename(chat_name):
    """Normalize untrusted chat file input to a safe '*.json' filename."""
    chat_file = os.path.basename((chat_name or "").strip())
    if chat_file and not chat_file.endswith('.json'):
        chat_file += '.json'
    return chat_file


def resolve_chat_path(chat_name):
    """Normalize a chat name and return (sanitized_filename, full_path)."""
    chat_file = normalize_chat_filename(chat_name)
    chat_path = os.path.join(state.chats_dir, chat_file)
    return chat_file, chat_path


# ─── Checkpoint ID Extraction ─────────────────────────────────────

def extract_checkpoint_ids_from_messages(messages):
    """
    Extract ALL IDs that the checkpoint ledger may have stored for these messages.

    The checkpoint ledger keys entries by tool_call_id (e.g. 'call_abc123',
    'toolu_abc123') — the native LLM tool-call ID — NOT the chat message ID
    ('msg_abc123').  The revert/edit/regenerate endpoints collect chat-level
    msg_* IDs from the history, which will NEVER match the ledger.

    This function scans each message's content parts for 'tool_use' entries
    and extracts their 'id' field, returning a unified set of BOTH chat
    message IDs and embedded tool_call_ids so the ledger lookup succeeds.
    """
    all_ids = set()
    for msg in messages:
        # 1. Chat-level message ID (msg_*)
        msg_id = msg.get('id')
        if msg_id:
            all_ids.add(msg_id)
        # 2. Embedded tool_call_ids from content parts (the ACTUAL ledger keys)
        content = msg.get('content')
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict):
                    # tool_use parts carry the tool_call_id in their 'id' field
                    if part.get('type') == 'tool_use':
                        tc_id = part.get('id')
                        if tc_id:
                            all_ids.add(tc_id)
                    # tool_result parts carry it in 'tool_use_id'
                    elif part.get('type') == 'tool_result':
                        tc_id = part.get('tool_use_id')
                        if tc_id:
                            all_ids.add(tc_id)
    return list(all_ids)


# ─── Per-Chat Storage ─────────────────────────────────────────────

def chat_storage_ids_for_filename(chat_file):
    """
    Return candidate chat IDs used by per-chat stores.

    We support both historical variants:
    - sanitized basename + md5 suffix (working memory / tools / context)
    - raw basename + md5 suffix (older checkpoint manager logic)
    """
    from pathlib import Path

    normalized = normalize_chat_filename(chat_file) or "default.json"
    base_name = Path(normalized).stem
    safe_name = re.sub(r'[^a-zA-Z0-9_-]', '_', base_name) or "default"
    hash_suffix = hashlib.md5(normalized.encode('utf-8')).hexdigest()[:8]

    ids = []
    for candidate in (f"{safe_name}_{hash_suffix}", f"{base_name}_{hash_suffix}"):
        if candidate and candidate not in ids:
            ids.append(candidate)
    return ids


def compute_message_revision_hash(messages):
    payload = json.dumps(
        [msg for msg in messages if isinstance(msg, dict)],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return "sha256:" + hashlib.sha256(payload.encode('utf-8')).hexdigest()


def compute_chat_revision_hash(chat_file):
    from server.core.locks import FileLockManager

    normalized_chat, chat_path = resolve_chat_path(chat_file)
    if not normalized_chat or not os.path.exists(chat_path):
        return ''
    try:
        with FileLockManager.lock(chat_path):
            _uuid, history = load_chat_messages(chat_path)
        return compute_message_revision_hash(history)
    except Exception:
        return ''


def extract_mutation_metadata_from_messages(messages):
    from server.engine.context_engine.mutation_tombstones import collect_mutation_targets

    return collect_mutation_targets([msg for msg in messages if isinstance(msg, dict)])


def find_previous_user_anchor(messages, start_index):
    try:
        end_index = min(int(start_index), len(messages))
    except Exception:
        end_index = len(messages)

    for idx in range(max(0, end_index) - 1, -1, -1):
        msg = messages[idx]
        if not isinstance(msg, dict):
            continue
        if msg.get('role') == 'system' and msg.get('system_event'):
            continue
        is_user = (msg.get('sender', '').lower() == 'user' or msg.get('role') == 'user')
        if is_user:
            return {
                "message_id": str(msg.get('id') or ''),
                "turn_id": msg.get('turn_id'),
            }
    return {
        "message_id": "",
        "turn_id": None,
    }


def resolve_chat_for_session(session_id):
    try:
        from uuid import UUID
        from server.core import get_session_manager

        sid = UUID(str(session_id))
        session_manager = get_session_manager(state.relay_dir)
        return normalize_chat_filename(session_manager.get_chat_file_for_session(sid) or '')
    except Exception:
        return ''


def resolve_chat_for_message_id(message_id):
    from server.core.locks import FileLockManager

    needle = str(message_id or '').strip()
    if not needle or not os.path.isdir(state.chats_dir):
        return ''

    for entry in os.listdir(state.chats_dir):
        if not entry.endswith('.json'):
            continue
        chat_path = os.path.join(state.chats_dir, entry)
        try:
            with FileLockManager.lock(chat_path):
                _uuid, history = load_chat_messages(chat_path)
            for msg in history:
                if not isinstance(msg, dict):
                    continue
                if str(msg.get('id') or '').strip() == needle:
                    return normalize_chat_filename(entry)
                content = msg.get('content')
                if not isinstance(content, list):
                    continue
                for part in content:
                    if not isinstance(part, dict):
                        continue
                    if str(part.get('id') or '').strip() == needle:
                        return normalize_chat_filename(entry)
                    if str(part.get('tool_use_id') or '').strip() == needle:
                        return normalize_chat_filename(entry)
        except Exception:
            continue
    return ''


def get_current_workspace_id():
    project_root = state.get_active_project_root()
    try:
        if callable(getattr(state, 'get_project_id', None)):
            workspace_id = state.get_project_id(project_root)
            if workspace_id:
                return str(workspace_id)
    except Exception:
        pass
    if not project_root:
        return ''
    return hashlib.md5(os.path.abspath(project_root).encode('utf-8')).hexdigest()


def persist_mutation_tombstone(chat_file, tombstone, message_revision_hash=''):
    from server.engine.context_engine.mutation_store import append_mutation_tombstone

    project_root = state.get_active_project_root()
    project_id = state.get_project_id(project_root) if callable(getattr(state, 'get_project_id', None)) else None
    return append_mutation_tombstone(
        project_root=project_root,
        relay_dir=state.relay_dir,
        chat_file=chat_file,
        tombstone=tombstone,
        message_revision_hash=message_revision_hash,
        project_id=project_id,
    )


def persist_rejected_staged_change_tombstone(chat_file, filepath, call_id=''):
    from server.engine.context_engine.mutation_tombstones import build_rejected_staged_change_tombstone

    return persist_mutation_tombstone(
        chat_file,
        build_rejected_staged_change_tombstone(
            workspace_id=get_current_workspace_id(),
            chat_file=chat_file,
            filepath=filepath,
            call_id=call_id,
            trigger_message_id=str(call_id or filepath),
        ),
        message_revision_hash=compute_chat_revision_hash(chat_file),
    )


# ─── Directory Tree Merge ─────────────────────────────────────────

def _merge_directory_trees(source_dir, target_dir):
    """Merge source directory contents into target with deterministic conflict handling."""
    from pathlib import Path

    source = Path(source_dir)
    target = Path(target_dir)
    target.mkdir(parents=True, exist_ok=True)

    stats = {"moved": 0, "replaced": 0, "skipped": 0}

    for child in list(source.iterdir()):
        dest = target / child.name

        if child.is_dir():
            if dest.exists() and dest.is_dir():
                nested = _merge_directory_trees(child, dest)
                stats["moved"] += nested["moved"]
                stats["replaced"] += nested["replaced"]
                stats["skipped"] += nested["skipped"]
                try:
                    child.rmdir()
                except OSError:
                    pass
            elif dest.exists():
                collision_dest = target / f"{child.name}.migrated_{int(time.time())}"
                shutil.move(str(child), str(collision_dest))
                stats["moved"] += 1
            else:
                shutil.move(str(child), str(dest))
                stats["moved"] += 1
            continue

        if not dest.exists():
            shutil.move(str(child), str(dest))
            stats["moved"] += 1
            continue

        try:
            src_mtime = child.stat().st_mtime
            dst_mtime = dest.stat().st_mtime
        except Exception:
            src_mtime = 0
            dst_mtime = 0

        if src_mtime >= dst_mtime:
            if dest.is_dir():
                shutil.rmtree(dest)
            else:
                dest.unlink()
            shutil.move(str(child), str(dest))
            stats["replaced"] += 1
        else:
            try:
                child.unlink()
            except Exception:
                pass
            stats["skipped"] += 1

    try:
        source.rmdir()
    except OSError:
        pass

    return stats


# ─── Chat Rename Migration ───────────────────────────────────────

def migrate_chat_storage_on_rename(workspace_root, old_chat_file, new_chat_file):
    """Move per-chat .pinpals state to follow chat filename renames."""
    from pathlib import Path

    result = {
        "migrated_dirs": 0,
        "moved_items": 0,
        "replaced_items": 0,
        "skipped_items": 0,
        "details": [],
    }

    try:
        old_ids = chat_storage_ids_for_filename(old_chat_file)
        new_ids = chat_storage_ids_for_filename(new_chat_file)
        pinpals_root = Path(workspace_root) / ".pinpals"

        if not pinpals_root.exists():
            return result

        seen_pairs = set()
        for old_id, new_id in zip(old_ids, new_ids):
            if not old_id or not new_id or old_id == new_id:
                continue
            pair_key = (old_id, new_id)
            if pair_key in seen_pairs:
                continue
            seen_pairs.add(pair_key)

            migration_targets = [
                (pinpals_root / old_id, pinpals_root / new_id, "working_memory_artifacts"),
                (pinpals_root / "checkpoints" / old_id, pinpals_root / "checkpoints" / new_id, "context_checkpoints"),
            ]

            for src_dir, dst_dir, category in migration_targets:
                if not src_dir.exists():
                    continue

                if not dst_dir.exists():
                    dst_dir.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(src_dir), str(dst_dir))
                    result["migrated_dirs"] += 1
                    result["details"].append({
                        "category": category,
                        "from": str(src_dir),
                        "to": str(dst_dir),
                        "mode": "move",
                    })
                    continue

                merge_stats = _merge_directory_trees(src_dir, dst_dir)
                result["migrated_dirs"] += 1
                result["moved_items"] += merge_stats["moved"]
                result["replaced_items"] += merge_stats["replaced"]
                result["skipped_items"] += merge_stats["skipped"]
                result["details"].append({
                    "category": category,
                    "from": str(src_dir),
                    "to": str(dst_dir),
                    "mode": "merge",
                    **merge_stats,
                })

    except Exception as e:
        result["error"] = str(e)

    return result


# ─── Runtime State Reset ──────────────────────────────────────────

def reset_runtime_state_after_history_mutation(chat_file, reason, remaining_message_count):
    """
    Reset runtime state tied to a chat after truncating its history.

    This hardens revert/edit/regenerate against stale in-memory context leaks.
    """
    status = {
        "session_found": False,
        "session_reset": False,
        "session_memory_cleared": False,
    }

    try:
        from server.core import get_session_manager

        normalized_chat = normalize_chat_filename(chat_file)
        if not normalized_chat:
            return status

        sm = get_session_manager(state.relay_dir)
        project_root = state.get_active_project_root() if callable(getattr(state, 'get_active_project_root', None)) else getattr(state, 'active_project_root', '')
        session_id = sm.get_session_id_for_chat(normalized_chat, project_root)
        if not session_id:
            return status

        status["session_found"] = True
        status["session_id"] = str(session_id)

        try:
            status["session_reset"] = bool(
                sm.reset_session_for_chat(
                    normalized_chat,
                    reason=reason,
                    message_count=remaining_message_count,
                    project_path=project_root,
                )
            )
        except Exception as reset_err:
            status["session_reset_error"] = str(reset_err)

        if state.memory_available and state.session_memory:
            try:
                state.session_memory.clear(session_id=str(session_id))
                status["session_memory_cleared"] = True
            except Exception as mem_err:
                status["session_memory_error"] = str(mem_err)

    except Exception as e:
        status["error"] = str(e)

    return status
