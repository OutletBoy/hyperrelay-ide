import json
import os
import traceback

from server.core.chat_io import load_chat_messages, save_chat_messages
from server.engine_rebuild.chat_file_lock import acquire as _acquire_chat_lock
from server.engine.context_engine.mutation_tombstones import build_superseded_branch_tombstone
from server.routes.shared_state import state
from server.routes.chat_helpers import (
    compute_message_revision_hash,
    extract_checkpoint_ids_from_messages,
    find_previous_user_anchor,
    get_current_workspace_id,
    persist_mutation_tombstone,
    reset_runtime_state_after_history_mutation,
)


def _post_chat_edit(handler):
    """Phase 23: Edit a user message — update text, restore file checkpoints
    for removed messages, truncate history, return info for auto-send."""
    try:
        content_length = int(handler.headers['Content-Length'])
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8'))

        message_id = data.get('message_id')
        new_text = data.get('new_text', '').strip()
        chat_file = data.get('chat', 'default.json')

        if not message_id:
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "Missing message_id"}).encode('utf-8'))
            return True

        if not new_text:
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "new_text cannot be empty"}).encode('utf-8'))
            return True

        chat_file = os.path.basename(chat_file)
        if not chat_file.endswith('.json'):
            chat_file += '.json'
        chat_path = os.path.join(state.chats_dir, chat_file)

        if not os.path.exists(chat_path):
            handler.send_response(404)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "Chat file not found"}).encode('utf-8'))
            return True

        print(f"✏️ [Phase 23] Edit message request: {message_id[:16]}...")

        with _acquire_chat_lock(chat_path):
            chat_uuid, history = load_chat_messages(chat_path)

            target_idx = None
            for i, msg_obj in enumerate(history):
                if msg_obj.get('id') == message_id:
                    target_idx = i
                    break

            if target_idx is None:
                handler.send_response(404)
                handler.send_header('Content-type', 'application/json')
                handler.end_headers()
                handler.wfile.write(json.dumps({"error": "Message not found in chat history"}).encode('utf-8'))
                return True

            target_msg = history[target_idx]
            is_user = (target_msg.get('sender', '').lower() == 'user' or target_msg.get('role', '') == 'user')
            if not is_user:
                handler.send_response(400)
                handler.send_header('Content-type', 'application/json')
                handler.end_headers()
                handler.wfile.write(json.dumps({"error": "Can only edit user messages"}).encode('utf-8'))
                return True

            dead_messages = history[target_idx + 1:]
            dead_msg_ids = extract_checkpoint_ids_from_messages(dead_messages)
            messages_removed = sum(
                1 for m in dead_messages
                if not (m.get('role') == 'system' and m.get('system_event'))
            )

            print(f"✏️ [Phase 23] Edit: removing {messages_removed} messages after target, {len(dead_msg_ids)} IDs for checkpoint restore")

            files_restored = 0
            if dead_msg_ids:
                checkpoint_manager = state.get_checkpoint_manager(state.get_active_project_root())
                success, msg, files_restored = checkpoint_manager.revert_and_remove_by_message_ids(dead_msg_ids)
                if not success:
                    print(f"⚠️ [Phase 23] File checkpoint restore partial failure: {msg}")

            checkpoints_cleared = 0
            if dead_messages:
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
                        remaining_message_count=target_idx,
                    )
                except Exception as ctx_err:
                    print(f"⚠️ [Phase 23] Context checkpoint cleanup failed: {ctx_err}")

            history[target_idx]['message'] = new_text
            if 'content' in history[target_idx] and isinstance(history[target_idx]['content'], str):
                history[target_idx]['content'] = new_text

            history = history[:target_idx + 1]

            save_chat_messages(chat_path, chat_uuid, history)

        runtime_reset = reset_runtime_state_after_history_mutation(
            chat_file=chat_file,
            reason=f"edit:{message_id}",
            remaining_message_count=len(history)
        )

        target_agent = target_msg.get('target', 'windsurf')

        if dead_messages:
            try:
                persist_mutation_tombstone(
                    chat_file,
                    build_superseded_branch_tombstone(
                        workspace_id=get_current_workspace_id(),
                        chat_file=chat_file,
                        trigger_message_id=message_id,
                        trigger_turn_id=target_msg.get('turn_id'),
                        dead_messages=dead_messages,
                        replacement_message_id=message_id,
                        replacement_turn_id=target_msg.get('turn_id'),
                    ),
                    message_revision_hash=compute_message_revision_hash(history),
                )
            except Exception as tombstone_err:
                print(f"⚠️ [Phase 23] Edit tombstone persistence failed: {tombstone_err}")

        print(f"✅ [Phase 23] Edit complete: text updated, {messages_removed} messages removed, {files_restored} files restored, {checkpoints_cleared} checkpoints cleared")

        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({
            "status": "success",
            "edited_message_id": message_id,
            "messages_removed": messages_removed,
            "files_restored": files_restored,
            "checkpoints_cleared": checkpoints_cleared,
            "target": target_agent,
            "runtime_reset": runtime_reset,
        }).encode('utf-8'))
        return True

    except Exception as e:
        print(f"❌ [Phase 23] Edit error: {e}")
        traceback.print_exc()
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
        return True


def _post_chat_regenerate(handler):
    """Phase 23: Regenerate an AI response — remove AI message + everything after,
    restore file checkpoints, return the original user message for auto-send."""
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
            handler.wfile.write(json.dumps({"error": "Missing message_id"}).encode('utf-8'))
            return True

        chat_file = os.path.basename(chat_file)
        if not chat_file.endswith('.json'):
            chat_file += '.json'
        chat_path = os.path.join(state.chats_dir, chat_file)

        if not os.path.exists(chat_path):
            handler.send_response(404)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "Chat file not found"}).encode('utf-8'))
            return True

        print(f"🔄 [Phase 23] Regenerate request for AI message: {message_id[:16]}...")

        with _acquire_chat_lock(chat_path):
            chat_uuid, history = load_chat_messages(chat_path)

            target_idx = None
            for i, msg_obj in enumerate(history):
                if msg_obj.get('id') == message_id:
                    target_idx = i
                    break

            if target_idx is None:
                handler.send_response(404)
                handler.send_header('Content-type', 'application/json')
                handler.end_headers()
                handler.wfile.write(json.dumps({"error": "Message not found in chat history"}).encode('utf-8'))
                return True

            user_message_text = None
            user_message_target = 'windsurf'
            for i in range(target_idx - 1, -1, -1):
                msg = history[i]
                is_user = (msg.get('sender', '').lower() == 'user' or msg.get('role', '') == 'user')
                if msg.get('role') == 'system' and msg.get('system_event'):
                    continue
                if is_user:
                    user_message_text = msg.get('message') or msg.get('content', '')
                    if isinstance(user_message_text, list):
                        text_parts = [p.get('text', '') for p in user_message_text if isinstance(p, dict) and p.get('type') == 'text']
                        user_message_text = '\n'.join(text_parts)
                    user_message_target = msg.get('target', 'windsurf')
                    break

            if user_message_text is None:
                handler.send_response(400)
                handler.send_header('Content-type', 'application/json')
                handler.end_headers()
                handler.wfile.write(json.dumps({"error": "No preceding user message found to regenerate from"}).encode('utf-8'))
                return True

            dead_messages = history[target_idx:]
            dead_msg_ids = extract_checkpoint_ids_from_messages(dead_messages)
            messages_removed = sum(
                1 for m in dead_messages
                if not (m.get('role') == 'system' and m.get('system_event'))
            )

            print(f"🔄 [Phase 23] Regenerate: removing {messages_removed} messages from target onward, {len(dead_msg_ids)} IDs for checkpoint restore")

            files_restored = 0
            if dead_msg_ids:
                checkpoint_manager = state.get_checkpoint_manager(state.get_active_project_root())
                success, msg, files_restored = checkpoint_manager.revert_and_remove_by_message_ids(dead_msg_ids)
                if not success:
                    print(f"⚠️ [Phase 23] File checkpoint restore partial failure: {msg}")

            checkpoints_cleared = 0
            if dead_messages:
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
                        remaining_message_count=target_idx,
                    )
                except Exception as ctx_err:
                    print(f"⚠️ [Phase 23] Context checkpoint cleanup failed: {ctx_err}")

            history = history[:target_idx]

            save_chat_messages(chat_path, chat_uuid, history)

        runtime_reset = reset_runtime_state_after_history_mutation(
            chat_file=chat_file,
            reason=f"regenerate:{message_id}",
            remaining_message_count=len(history)
        )

        if dead_messages:
            try:
                anchor = find_previous_user_anchor(history, len(history))
                persist_mutation_tombstone(
                    chat_file,
                    build_superseded_branch_tombstone(
                        workspace_id=get_current_workspace_id(),
                        chat_file=chat_file,
                        trigger_message_id=message_id,
                        trigger_turn_id=dead_messages[0].get('turn_id') if isinstance(dead_messages[0], dict) else None,
                        dead_messages=dead_messages,
                        replacement_message_id=anchor.get('message_id', ''),
                        replacement_turn_id=anchor.get('turn_id'),
                    ),
                    message_revision_hash=compute_message_revision_hash(history),
                )
            except Exception as tombstone_err:
                print(f"⚠️ [Phase 23] Regenerate tombstone persistence failed: {tombstone_err}")

        print(f"✅ [Phase 23] Regenerate complete: {messages_removed} messages removed, {files_restored} files restored, {checkpoints_cleared} checkpoints cleared")

        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({
            "status": "success",
            "user_message": user_message_text,
            "target": user_message_target,
            "messages_removed": messages_removed,
            "files_restored": files_restored,
            "checkpoints_cleared": checkpoints_cleared,
            "runtime_reset": runtime_reset,
        }).encode('utf-8'))
        return True

    except Exception as e:
        print(f"❌ [Phase 23] Regenerate error: {e}")
        traceback.print_exc()
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
        return True
