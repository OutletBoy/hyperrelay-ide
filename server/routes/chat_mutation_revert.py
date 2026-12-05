import json
import os
from datetime import datetime

from server.core.chat_io import load_chat_messages, save_chat_messages
from server.engine_rebuild.chat_file_lock import acquire as _acquire_chat_lock
from server.engine.context_engine.mutation_tombstones import (
    build_legacy_diff_revert_tombstone,
    build_revert_branch_tombstone,
)
from server.routes.shared_state import state
from server.routes.chat_helpers import (
    chat_storage_ids_for_filename,
    compute_message_revision_hash,
    extract_checkpoint_ids_from_messages,
    get_current_workspace_id,
    init_json_file,
    persist_mutation_tombstone,
    reset_runtime_state_after_history_mutation,
)


def _post_revert(handler):
    """Unified revert endpoint - handles both:
    1. Phase 6 Time Travel (has message_id) -> checkpoint-based rollback
    2. Legacy diff-based revert (has file) -> swap old/new strings"""
    try:
        message_id_for_ack = ""
        chat_file_for_ack = "default.json"

        def _broadcast_revert_ack(ok, details=None, error=""):
            if not message_id_for_ack:
                return
            try:
                from server.engine.stream_broker import StreamBroker

                broker = StreamBroker.get_instance()
                payload_details = details if isinstance(details, dict) else {
                    "message_id": message_id_for_ack,
                    "chat": chat_file_for_ack,
                }
                broker.broadcast_command_ack(
                    command="chat.revert",
                    ok=bool(ok),
                    source="api.revert",
                    details=payload_details,
                    error=str(error or ""),
                )
            except Exception as ack_err:
                print(f"⚠️ [Revert] Failed to broadcast command ack: {ack_err}")

        content_length = int(handler.headers['Content-Length'])
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8'))
        message_id_for_ack = str(data.get('message_id') or '').strip()
        chat_file_for_ack = str(data.get('chat', 'default.json') or 'default.json')

        message_id = message_id_for_ack
        if message_id:
            chat_file = data.get('chat', 'default.json')
            print(f"⏪ [Time Travel] Rolling back to message: {message_id[:16]}...")

            chat_file = os.path.basename(chat_file)
            if not chat_file.endswith('.json'):
                chat_file += '.json'
            chat_path = os.path.join(state.chats_dir, chat_file)

            messages_removed = 0
            draft_message = ""
            dead_msg_ids = []
            dead_messages = []
            history = []
            kept_messages = []
            remaining_message_count = None
            target_turn_id = None
            workspace_path = os.path.dirname(state.chats_dir)
            artifact_revert_plan = {
                "count": 0,
                "files": [],
                "artifacts": [],
            }
            artifact_cleanup = {
                "deleted_count": 0,
                "deleted_files": [],
                "registry_entries_removed": 0,
                "errors": [],
            }
            runtime_reset = {
                "session_found": False,
                "session_reset": False,
                "session_memory_cleared": False,
            }

            if os.path.exists(chat_path):
                try:
                    with _acquire_chat_lock(chat_path):
                        chat_uuid, history = load_chat_messages(chat_path)

                        target_idx = None
                        for i, msg_obj in enumerate(history):
                            if msg_obj.get('id') == message_id:
                                target_idx = i
                                break

                        if target_idx is not None:
                            kept_messages = history[:target_idx]
                            dead_messages = history[target_idx:]
                            dead_msg_ids = extract_checkpoint_ids_from_messages(dead_messages)

                            try:
                                from server.engine.revert_artifacts import build_artifact_revert_plan

                                artifact_revert_plan = build_artifact_revert_plan(
                                    dead_messages=dead_messages,
                                    kept_messages=kept_messages,
                                    project_root=state.get_active_project_root(),
                                    workspace_root=workspace_path,
                                    candidate_chat_ids=chat_storage_ids_for_filename(chat_file),
                                )
                                if artifact_revert_plan.get("count", 0):
                                    print(
                                        f"🧹 [Revert] Planned artifact cleanup: "
                                        f"{artifact_revert_plan.get('count', 0)} file(s)"
                                    )
                            except Exception as artifact_plan_err:
                                print(f"⚠️ [Revert] Failed to build artifact cleanup plan: {artifact_plan_err}")

                            print(f"🎯 [Precise Undo] IDs for checkpoint lookup ({len(dead_msg_ids)}): {dead_msg_ids[:10]}")

                            _target_msg = history[target_idx]
                            target_turn_id = _target_msg.get('turn_id')
                            _raw = _target_msg.get('message', '')
                            if not _raw:
                                _content = _target_msg.get('content', '')
                                if isinstance(_content, list):
                                    _text_parts = [
                                        p.get('text', '') for p in _content
                                        if isinstance(p, dict) and p.get('type') == 'text'
                                    ]
                                    _raw = '\n\n'.join(t for t in _text_parts if t)
                                elif isinstance(_content, str):
                                    _raw = _content
                            draft_message = _raw if isinstance(_raw, str) else ''

                            history = history[:target_idx]
                            messages_removed = sum(
                                1 for m in dead_messages
                                if not (m.get('role') == 'system' and m.get('system_event'))
                            )

                            save_chat_messages(chat_path, chat_uuid, history)

                            remaining_message_count = len(history)
                            print(f"📝 [Undo & Edit] Truncated chat: removed {messages_removed} messages, extracted draft")
                        else:
                            print(f"⚠️ [Undo & Edit] Message ID not found in chat history")
                except Exception as chat_err:
                    print(f"⚠️ [Undo & Edit] Chat truncation failed: {chat_err}")

            checkpoint_manager = state.get_checkpoint_manager(state.get_active_project_root())
            success, msg, files_restored = checkpoint_manager.revert_and_remove_by_message_ids(dead_msg_ids)

            checkpoints_cleared = 0
            try:
                from server.engine.checkpoint_manager import CheckpointManager
                context_checkpoint_manager = CheckpointManager(
                    state.get_active_project_root(),
                    model="unknown",
                    chat_file=chat_file
                )
                checkpoints_cleared = context_checkpoint_manager.invalidate_checkpoints_for_messages(
                    dead_msg_ids,
                    dead_messages=dead_messages,
                    remaining_message_count=remaining_message_count,
                )
            except Exception as ctx_err:
                print(f"⚠️ [Revert] Context checkpoint cleanup failed: {ctx_err}")

            artifacts_deleted = 0
            if artifact_revert_plan.get("count", 0):
                try:
                    from server.engine.revert_artifacts import apply_artifact_revert_plan

                    artifact_cleanup = apply_artifact_revert_plan(artifact_revert_plan)
                    artifacts_deleted = int(artifact_cleanup.get("deleted_count", 0) or 0)
                    if artifact_cleanup.get("errors"):
                        print(f"⚠️ [Revert] Artifact cleanup reported errors: {artifact_cleanup['errors']}")
                except Exception as artifact_cleanup_err:
                    artifact_cleanup["errors"].append(str(artifact_cleanup_err))
                    print(f"⚠️ [Revert] Artifact cleanup failed: {artifact_cleanup_err}")

            if remaining_message_count is not None:
                runtime_reset = reset_runtime_state_after_history_mutation(
                    chat_file=chat_file,
                    reason=f"revert:{message_id}",
                    remaining_message_count=remaining_message_count,
                )

            if not success:
                print(f"❌ [Precise Undo] File rollback FAILED: {msg}")
                _broadcast_revert_ack(
                    False,
                    details={
                        "message_id": message_id,
                        "chat": chat_file,
                        "files_restored": files_restored,
                        "messages_removed": messages_removed,
                        "checkpoints_cleared": checkpoints_cleared,
                        "artifacts_deleted": artifacts_deleted,
                    },
                    error=f"Revert failed: {msg}",
                )
                handler.send_response(500)
                handler.send_header('Content-type', 'application/json')
                handler.end_headers()
                handler.wfile.write(json.dumps({
                    "status": "error",
                    "error": f"Revert failed: {msg}",
                    "message": msg,
                    "files_restored": files_restored,
                    "messages_removed": messages_removed,
                    "checkpoints_cleared": checkpoints_cleared,
                    "artifacts_deleted": artifacts_deleted,
                    "artifact_registry_entries_removed": int(artifact_cleanup.get("registry_entries_removed", 0) or 0),
                    "artifact_cleanup_errors": list(artifact_cleanup.get("errors", []) or []),
                    "runtime_reset": runtime_reset,
                }).encode('utf-8'))
                return True

            print(
                f"✅ [Precise Undo] Rollback complete: {files_restored} files, "
                f"{messages_removed} messages, {checkpoints_cleared} checkpoints, "
                f"{artifacts_deleted} artifacts"
            )

            _broadcast_revert_ack(
                True,
                details={
                    "message_id": message_id,
                    "chat": chat_file,
                    "files_restored": files_restored,
                    "messages_removed": messages_removed,
                    "checkpoints_cleared": checkpoints_cleared,
                    "artifacts_deleted": artifacts_deleted,
                },
            )

            if dead_messages:
                try:
                    persist_mutation_tombstone(
                        chat_file,
                        build_revert_branch_tombstone(
                            workspace_id=get_current_workspace_id(),
                            chat_file=chat_file,
                            trigger_message_id=message_id,
                            trigger_turn_id=target_turn_id,
                            dead_messages=dead_messages,
                        ),
                        message_revision_hash=compute_message_revision_hash(history),
                    )
                except Exception as tombstone_err:
                    print(f"⚠️ [Revert] Time-travel tombstone persistence failed: {tombstone_err}")

            handler.send_response(200)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({
                "status": "success",
                "message": msg,
                "files_restored": files_restored,
                "messages_removed": messages_removed,
                "checkpoints_cleared": checkpoints_cleared,
                "artifacts_deleted": artifacts_deleted,
                "artifact_registry_entries_removed": int(artifact_cleanup.get("registry_entries_removed", 0) or 0),
                "artifact_cleanup_errors": list(artifact_cleanup.get("errors", []) or []),
                "draft_message": draft_message,
                "runtime_reset": runtime_reset,
            }).encode('utf-8'))
            return True

        file_path = data.get('file')
        action = data.get('action')
        old_string = data.get('old_string')
        new_string = data.get('new_string')
        chat_file = data.get('chat', 'default.json')

        chat_file = os.path.basename(chat_file)
        if not chat_file.endswith('.json'):
            chat_file += '.json'
        chat_path = os.path.join(state.chats_dir, chat_file)

        if not os.path.exists(chat_path):
            init_json_file(chat_path, [])

        if not file_path:
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "For legacy revert, 'file' path is required. For Time Travel, use 'message_id'."}).encode('utf-8'))
            return True

        if action == 'delete':
            if os.path.exists(file_path):
                os.remove(file_path)
                with _acquire_chat_lock(chat_path):
                    chat_uuid, history = load_chat_messages(chat_path)
                    history.append({
                        "sender": "System",
                        "message": f"[Reverted] File {file_path} has been deleted",
                        "timestamp": datetime.now().isoformat(),
                        "target": "system"
                    })
                    save_chat_messages(chat_path, chat_uuid, history)
                try:
                    persist_mutation_tombstone(
                        chat_file,
                        build_legacy_diff_revert_tombstone(
                            workspace_id=get_current_workspace_id(),
                            chat_file=chat_file,
                            trigger_message_id=str(data.get('message_id') or f"legacy:{file_path}:delete"),
                            file_path=file_path,
                        ),
                        message_revision_hash=compute_message_revision_hash(history),
                    )
                except Exception as tombstone_err:
                    print(f"⚠️ [Revert] Legacy delete tombstone persistence failed: {tombstone_err}")
                handler.send_response(200)
                handler.send_header('Content-type', 'application/json')
                handler.end_headers()
                handler.wfile.write(json.dumps({
                    "status": "deleted",
                    "file": file_path
                }).encode('utf-8'))
            else:
                handler.send_response(400)
                handler.send_header('Content-type', 'application/json')
                handler.end_headers()
                handler.wfile.write(json.dumps({"error": "File not found - may have already been deleted"}).encode('utf-8'))
            return True

        if old_string is None or new_string is None:
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "old_string and new_string required"}).encode('utf-8'))
            return True

        if not os.path.exists(file_path):
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "File not found"}).encode('utf-8'))
            return True

        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()

        if new_string not in content:
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "Edit not found in file - may have already been reverted"}).encode('utf-8'))
            return True

        reverted_content = content.replace(new_string, old_string, 1)

        with open(file_path, 'w', encoding='utf-8') as f:
            f.write(reverted_content)

        with _acquire_chat_lock(chat_path):
            chat_uuid, history = load_chat_messages(chat_path)

            history.append({
                "sender": "System",
                "message": f"[Reverted] Edit in {file_path} has been undone",
                "timestamp": datetime.now().isoformat(),
                "target": "system"
            })

            save_chat_messages(chat_path, chat_uuid, history)

        try:
            persist_mutation_tombstone(
                chat_file,
                build_legacy_diff_revert_tombstone(
                    workspace_id=get_current_workspace_id(),
                    chat_file=chat_file,
                    trigger_message_id=str(data.get('message_id') or f"legacy:{file_path}"),
                    file_path=file_path,
                ),
                message_revision_hash=compute_message_revision_hash(history),
            )
        except Exception as tombstone_err:
            print(f"⚠️ [Revert] Legacy diff tombstone persistence failed: {tombstone_err}")

        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({
            "status": "reverted",
            "file": file_path
        }).encode('utf-8'))
        return True

    except Exception as e:
        print(f"Error reverting: {e}")
        _broadcast_revert_ack(False, error=str(e))
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
        return True
