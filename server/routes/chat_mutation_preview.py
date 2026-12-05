import json
import os
import traceback

from server.routes.shared_state import state
from server.core.chat_io import load_chat_messages
from server.routes.chat_helpers import extract_checkpoint_ids_from_messages, chat_storage_ids_for_filename


def _post_revert_preview(handler):
    """Preview what would happen if we reverted to a specific message.
    Returns impact report WITHOUT actually performing the revert.
    Phase 32 FIX: Use PRECISE UNDO logic (message ID filtering), not time-based rollback."""
    try:
        content_length = int(handler.headers['Content-Length'])
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8'))

        message_id = data.get('message_id')
        chat_file = data.get('chat', 'default.json')

        if not message_id:
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({
                "status": "error",
                "error": "Missing message_id"
            }).encode('utf-8'))
            return True

        chat_file = os.path.basename(chat_file)
        if not chat_file.endswith('.json'):
            chat_file += '.json'
        chat_path = os.path.join(state.chats_dir, chat_file)

        dead_msg_ids = []
        dead_messages = []
        kept_messages = []

        if os.path.exists(chat_path):
            try:
                _uuid, history = load_chat_messages(chat_path)

                target_idx = None
                for i, msg_obj in enumerate(history):
                    if msg_obj.get('id') == message_id:
                        target_idx = i
                        break

                if target_idx is not None:
                    kept_messages = history[:target_idx]
                    dead_messages = history[target_idx:]
                    dead_msg_ids = extract_checkpoint_ids_from_messages(dead_messages)
                    print(f"🎯 [Preview] Scoped to {len(dead_msg_ids)} IDs: {dead_msg_ids[:10]}")
            except Exception as chat_err:
                print(f"⚠️ [Preview] Failed to load chat: {chat_err}")

        checkpoint_manager = state.get_checkpoint_manager(state.get_active_project_root())
        impact_list = checkpoint_manager.preview_rollback_by_ids(dead_msg_ids)

        relay_workspace_path = os.path.dirname(state.chats_dir)
        artifacts_affected = {"count": 0, "artifacts": []}
        try:
            from server.engine.revert_artifacts import build_artifact_revert_plan

            artifact_plan = build_artifact_revert_plan(
                dead_messages=dead_messages,
                kept_messages=kept_messages,
                project_root=state.get_active_project_root(),
                workspace_root=relay_workspace_path,
                candidate_chat_ids=chat_storage_ids_for_filename(chat_file),
            )
            artifacts_affected = {
                "count": int(artifact_plan.get("count", 0) or 0),
                "artifacts": list(artifact_plan.get("artifacts", []) or []),
            }
        except Exception as artifact_preview_err:
            print(f"⚠️ [Preview] Artifact impact preview failed: {artifact_preview_err}")

        from server.engine.checkpoint_manager import CheckpointManager
        context_checkpoint_manager = CheckpointManager(
            state.get_active_project_root(),
            model="unknown",
            chat_file=chat_file
        )
        if dead_messages:
            dead_ids_for_preview = extract_checkpoint_ids_from_messages(dead_messages)
            checkpoints_affected = context_checkpoint_manager.preview_checkpoint_invalidation(
                dead_ids_for_preview,
                dead_messages=dead_messages,
            )
        else:
            checkpoints_affected = {"count": 0, "checkpoints": []}

        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({
            "status": "success",
            "impact": impact_list,
            "artifacts_affected": artifacts_affected,
            "checkpoints_affected": checkpoints_affected
        }).encode('utf-8'))
        return True

    except Exception as e:
        print(f"❌ [Preview] Error: {e}")
        traceback.print_exc()
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({
            "status": "error",
            "error": str(e)
        }).encode('utf-8'))
        return True
