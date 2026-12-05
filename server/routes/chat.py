"""
T7.2 Route Handlers — Chat Operations

Handles GET: /api/history, /api/chats, /api/chats/location (chat_location.py), /api/chat/search
Handles POST: /api/send, /api/save_partial, /api/broadcast,
              /api/chats (create), /api/chats/rename, /api/chats/delete

Heavy mutation endpoints (edit, regenerate, revert) live in chat_mutations.py.
"""

import base64
import json
import os
import traceback
import uuid
from datetime import datetime, timezone

from server.engine.context_engine import compute_next_turn_id
from server.engine.context_engine.search_runtime import index_saved_user_message, search_chat_index_results
from server.engine.heartbeat import get_heartbeat_service
from server.engine.heartbeat.runtime_control import request_user_preemption
from server.routes.shared_state import state
from server.routes.chat_location import handle_get_location as handle_get_chats_location
from server.core.chat_io import load_chat_messages, save_chat_messages
from server.chatsync import record_mutation
from server.routes import send_turn_gate
from server.engine_rebuild.chat_file_lock import acquire as _acquire_chat_lock
from server.engine_rebuild.chat_gc import gc_deleted_chat
from server.engine_rebuild.work_store import delete_chat_work
from server.chat_attachment_cleanup import read_chat_text, remove_copies_of_deleted_chat
from server.routes.handler_utils import (
    read_json_body,
    send_json_response,
    send_json_error,
)
from server.routes.chat_helpers import (
    init_json_file,
    normalize_chat_filename,
    resolve_chat_path,
    migrate_chat_storage_on_rename,
)


# ═══════════════════════════════════════════════════════════════════
# GET handlers
# ═══════════════════════════════════════════════════════════════════

def handle_get(handler, path, query):
    """Handle GET requests for chat endpoints.
    Returns True if handled, False to fall through."""
    if path.startswith('/api/history'):
        return _get_history(handler, query)
    elif path == '/api/chats':
        return _get_chats(handler, query)
    elif path == '/api/chats/location':
        return handle_get_chats_location(handler)
    elif path.startswith('/api/chat/search'):
        return _get_chat_search(handler, query)
    return False


# ═══════════════════════════════════════════════════════════════════
# POST handlers
# ═══════════════════════════════════════════════════════════════════

def handle_post(handler, path):
    """Handle POST requests for chat endpoints.
    Returns True if handled, False to fall through."""
    if path == '/api/send':
        return _post_send(handler)
    elif path == '/api/save_partial':
        return _post_save_partial(handler)
    elif path == '/api/broadcast':
        return _post_broadcast(handler)
    elif path == '/api/chats':
        return _post_chats_create(handler)
    elif path == '/api/chats/rename':
        return _post_chats_rename(handler)
    elif path == '/api/chats/delete':
        return _post_chats_delete(handler)
    elif path == '/api/chat/dismiss-error':
        return _post_dismiss_error(handler)
    return False


# ───────────────────────────────────────────────────────────────────
# GET /api/history
# ───────────────────────────────────────────────────────────────────

def _get_history(handler, query):
    """Return chat history JSON for the requested chat file."""
    chat_name = query.get('chat', ['default.json'])[0]

    # Security check: ensure filename is just a basename
    chat_name = os.path.basename(chat_name)
    if not chat_name.endswith('.json'):
        chat_name += '.json'

    chat_path = os.path.join(state.chats_dir, chat_name)

    handler.send_response(200)
    handler.send_header('Content-type', 'application/json')
    handler.end_headers()
    try:
        if os.path.exists(chat_path):
            # Use lock to prevent reading partial writes
            with _acquire_chat_lock(chat_path):
                with open(chat_path, 'r', encoding='utf-8-sig') as f:
                    content = f.read().strip()
                    if not content: content = "[]"
                    try:
                        json.loads(content)
                    except json.JSONDecodeError:
                        content = "[]"
                    handler.wfile.write(content.encode('utf-8'))
        else:
            handler.wfile.write(json.dumps([]).encode('utf-8'))
    except Exception as e:
        print(f"Error reading history: {e}")
        handler.wfile.write(json.dumps([]).encode('utf-8'))
    return True


# ───────────────────────────────────────────────────────────────────
# GET /api/chats
# ───────────────────────────────────────────────────────────────────

def _get_chats(handler, query):
    """List available chat files."""
    try:
        print(f"📂 [/api/chats] CHATS_DIR = {state.chats_dir}")
        # T1.0 §6A: Ensure chats directory exists (fresh project)
        os.makedirs(state.chats_dir, exist_ok=True)
        # Dotfiles excluded: .fork-backup-*.json truncator sidecars live in
        # this dir and must never surface as chats (2026-06-11 fix).
        files = [f for f in os.listdir(state.chats_dir)
                 if f.endswith('.json') and not f.startswith('.')]
        # T1.0 §6A: Auto-create default.json if chats dir is empty or default missing
        if not files or 'default.json' not in files:
            default_path = os.path.join(state.chats_dir, 'default.json')
            if not os.path.exists(default_path):
                save_chat_messages(default_path, None, [])
                print(f"📂 [/api/chats] Auto-created default.json")
            files = [f for f in os.listdir(state.chats_dir)
                     if f.endswith('.json') and not f.startswith('.')]
        print(f"📂 [/api/chats] Found {len(files)} chat files")
        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"files": files}).encode('utf-8'))
    except Exception as e:
        print(f"Error listing chats: {e}")
        handler.send_response(500)
        handler.end_headers()
    return True


# ───────────────────────────────────────────────────────────────────
# GET /api/chat/search
# ───────────────────────────────────────────────────────────────────

def _get_chat_search(handler, query):
    """Phase 26: Cross-chat search endpoint."""
    search_query = query.get('q', [''])[0].strip()
    chat_filter = query.get('chat', [None])[0]
    try:
        limit = min(int(query.get('limit', ['50'])[0]), 100)
    except (ValueError, TypeError):
        limit = 50

    handler.send_response(200)
    handler.send_header('Content-type', 'application/json')
    handler.end_headers()

    # Minimum query length guard
    if not search_query or len(search_query) < 2:
        handler.wfile.write(json.dumps({
            "ok": True, "query": search_query, "total": 0, "results": []
        }).encode('utf-8'))
        return True

    try:
        project_root = state.get_active_project_root() if callable(getattr(state, 'get_active_project_root', None)) else state.active_project_root
        project_id = state.get_project_id(project_root) if callable(getattr(state, 'get_project_id', None)) else None
        results = list(
            search_chat_index_results(
                project_root=project_root,
                relay_dir=state.relay_dir,
                query=search_query,
                chat_file=chat_filter,
                limit=limit,
                project_id=project_id,
                chats_dir=state.chats_dir,
            )
        )
    except Exception as e:
        print(f"[T8.3] Indexed chat search failed: {e}")
        results = []

    handler.wfile.write(json.dumps({
        "ok": True,
        "query": search_query,
        "total": len(results),
        "results": results
    }).encode('utf-8'))
    return True


# ───────────────────────────────────────────────────────────────────
# POST /api/chats  (create new chat)
# ───────────────────────────────────────────────────────────────────

def _post_chats_create(handler):
    """Create a new chat file."""
    content_length = int(handler.headers['Content-Length'])
    post_data = handler.rfile.read(content_length)
    try:
        data = json.loads(post_data.decode('utf-8'))
        name = data.get('name')
        if not name:
            raise ValueError("Name required")

        filename = os.path.basename(name)
        if not filename.endswith('.json'):
            filename += '.json'

        filepath = os.path.join(state.chats_dir, filename)
        if os.path.exists(filepath):
            raise ValueError("Chat already exists")

        init_json_file(filepath, [])

        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"status": "created", "file": filename}).encode('utf-8'))
        return True
    except Exception as e:
        handler.send_response(400)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
        return True


# ───────────────────────────────────────────────────────────────────
# POST /api/chats/rename
# ───────────────────────────────────────────────────────────────────

def _post_chats_rename(handler):
    """Rename a chat file with session migration."""
    content_length = int(handler.headers['Content-Length'])
    post_data = handler.rfile.read(content_length)
    try:
        data = json.loads(post_data.decode('utf-8'))

        # Support both legacy camelCase (oldName/newName) and
        # newer snake_case (old_name/new_name) payloads from the UI.
        raw_old = data.get('old_name') or data.get('oldName') or ''
        raw_new = data.get('new_name') or data.get('newName') or ''

        old_name = normalize_chat_filename(raw_old)
        new_name = normalize_chat_filename(raw_new)

        if not old_name or not new_name:
            raise ValueError("Both old_name and new_name required")

        old_path = os.path.join(state.chats_dir, old_name)
        new_path = os.path.join(state.chats_dir, new_name)

        if not os.path.exists(old_path):
            raise ValueError("Source chat not found")
        if os.path.exists(new_path):
            raise ValueError("Destination chat already exists")

        os.rename(old_path, new_path)

        # Keep session continuity after rename (old -> new chat filename).
        session_mapping_updated = False
        session_mapping_error = None
        try:
            from server.core import get_session_manager
            sm = get_session_manager(state.relay_dir)
            project_root = state.get_active_project_root() if callable(getattr(state, 'get_active_project_root', None)) else getattr(state, 'active_project_root', '')
            session_mapping_updated = bool(sm.rename_chat_file(old_name, new_name, project_root))
        except Exception as sm_err:
            session_mapping_error = str(sm_err)
            print(f"⚠️ [Rename] Session mapping migration failed: {sm_err}")

        # Move per-chat .pinpals state so old checkpoints/working memory remain revertable.
        workspace_root = os.path.dirname(state.chats_dir)
        storage_migration = migrate_chat_storage_on_rename(workspace_root, old_name, new_name)

        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        # Include both new_file (for older code paths) and filename
        # which newer UIs expect when updating currentChat.
        handler.wfile.write(json.dumps({
            "status": "renamed",
            "new_file": new_name,
            "filename": new_name,
            "session_mapping_updated": session_mapping_updated,
            "session_mapping_error": session_mapping_error,
            "storage_migration": storage_migration,
        }).encode('utf-8'))
        return True
    except Exception as e:
        handler.send_response(400)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
        return True


# ───────────────────────────────────────────────────────────────────
# POST /api/chats/delete
# ───────────────────────────────────────────────────────────────────

def _post_chats_delete(handler):
    """Delete a chat file with checkpoint cleanup."""
    content_length = int(handler.headers['Content-Length'])
    post_data = handler.rfile.read(content_length)
    try:
        data = json.loads(post_data.decode('utf-8'))
        name = os.path.basename(data.get('name', ''))

        if not name: raise ValueError("Name required")
        if not name.endswith('.json'): name += '.json'

        filepath = os.path.join(state.chats_dir, name)
        if not os.path.exists(filepath):
            raise ValueError("Chat not found")

        # G2 quiescence: the whole teardown (read-uuid -> remove content -> GC
        # EditLog + sidecars) runs under the chat lock so a live writer cannot
        # race between our read and our delete.
        chat_uuid = None
        message_ids = []
        gc_result = {"editlog_purged": False, "sidecars_removed": 0}
        with _acquire_chat_lock(filepath):
            try:
                chat_uuid, chat_data = load_chat_messages(filepath)   # was discarded as _uuid
                message_ids = [m.get('id') for m in chat_data if isinstance(m, dict) and m.get('id')]
            except Exception as e:
                print(f"⚠️ [Cleanup] Could not load chat for GC: {e}")
            chat_text = read_chat_text(filepath)   # droppath D4: the copies it names

            os.remove(filepath)                                       # remove content file
            print(f"✅ [Chat] Deleted: {name}")

            # Track-3 S7a: reference-complete teardown of the EditLog session +
            # attributed .fork-backup sidecars (scoped to chat_uuid; forks untouched).
            gc_result = gc_deleted_chat(chat_uuid, chats_dir=state.chats_dir)

        # toolsfirst S3: its background tasks end, its todo list goes with it.
        delete_chat_work(chat_uuid, state.chats_dir, state.relay_dir)  # TODO: EXTRACT (sec-9: chat.py is past 700)

        # droppath D4: the copies this chat named, unless another chat names them.
        copies_removed = remove_copies_of_deleted_chat(chat_text, state.get_active_project_root(), state.chats_dir)

        # checkpoint_engine cleanup (the OUT system) stays as-is, by message id:
        checkpoints_removed = 0
        if message_ids:
            try:
                checkpoint_manager = state.get_checkpoint_manager(state.get_active_project_root())
                checkpoints_removed = checkpoint_manager.remove_checkpoints_by_message_ids(message_ids)
            except Exception as e:
                print(f"⚠️ [Cleanup] Failed to remove checkpoints: {e}")

        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({
            "status": "deleted",
            "file": name,
            "checkpoints_removed": checkpoints_removed,
            "message_ids_cleaned": len(message_ids),
            "editlog_purged": gc_result["editlog_purged"],
            "sidecars_removed": gc_result["sidecars_removed"],
            "copies_removed": copies_removed
        }).encode('utf-8'))
        return True
    except Exception as e:
        handler.send_response(400)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
        return True


# ───────────────────────────────────────────────────────────────────
# POST /api/send
# ───────────────────────────────────────────────────────────────────

def _post_send(handler):
    """Save a user message to chat JSON, enqueue for legacy targets, broadcast."""
    content_length = int(handler.headers['Content-Length'])
    post_data = handler.rfile.read(content_length)

    try:
        data = json.loads(post_data.decode('utf-8'))
        message = data.get('message')
        target = data.get('target', 'windsurf')  # Default to windsurf
        attachments = data.get('attachments')  # Get attachments if present
        chat_file = data.get('chat', 'default.json')

        # Phase 35: Debug logging
        if attachments:
            print(f"📨 [/api/send] Received {len(attachments)} attachment(s)")
        else:
            print(f"📨 [/api/send] No attachments received")

        # Validate chat file
        chat_file = os.path.basename(chat_file)
        if not chat_file.endswith('.json'): chat_file += '.json'
        chat_path = os.path.join(state.chats_dir, chat_file)
        print(f"DEBUG: CHATS_DIR = {state.chats_dir}")
        print(f"DEBUG: writing to {chat_path}")

        if not os.path.exists(chat_path):
            # Auto-create if missing? Or error? Let's auto-create for robustness
            init_json_file(chat_path, [])

        if not message:
            handler.send_response(400)
            handler.end_headers()
            return True

        # The chat's hold (409 while an answer arrives; a dead steer claim).
        if not send_turn_gate.begin_turn(handler, chat_file, data, state.chats_dir):
            return True

        timestamp = datetime.now(timezone.utc).isoformat()
        command_id = str(uuid.uuid4())[:8]

        # 1. Add to Command Queue (only for windsurf/antigravity, not external AI agents)
        if target in ['windsurf', 'antigravity']:
            queue_file = state.windsurf_queue if target == 'windsurf' else state.antigravity_queue

            # Read existing queue
            with open(queue_file, 'r', encoding='utf-8-sig') as f:
                queue_data = json.load(f)

            # Add new command
            new_command = {
                "id": command_id,
                "command": message,
                "processed": False,
                "timestamp": timestamp,
                "chat_context": chat_file  # Pass context to agent
            }
            queue_data['commands'].append(new_command)

            # Write back to queue
            with open(queue_file, 'w', encoding='utf-8') as f:
                json.dump(queue_data, f, indent=2)

        # 2. Add to Chat History (so user sees their own message immediately)
        # Lock the chat file for the entire read-modify-write cycle
        with _acquire_chat_lock(chat_path):
            chat_uuid, history = load_chat_messages(chat_path)

            # Phase 6: Generate unique message ID for Time Travel
            message_id = f"msg_{uuid.uuid4().hex[:12]}"
            turn_id = compute_next_turn_id(history if isinstance(history, list) else [])

            new_history_item = {
                "id": message_id,  # Phase 6: Message ID for checkpoint tracking
                "sender": "User",
                "message": message,
                "timestamp": timestamp,
                "target": target,
                "turn_id": turn_id
            }

            # Phase 37: Hardened image save logic with robust error handling
            if attachments:
                print(f"🔍 [Phase 37] Processing {len(attachments)} attachment(s)")

                # CRITICAL: Force creation of attachments directory using explicit path construction
                attach_dir = os.path.join(state.relay_dir, 'attachments')
                os.makedirs(attach_dir, exist_ok=True)
                print(f"📁 [Phase 37] Ensured attachments directory exists: {attach_dir}")

                safe_attachments = []
                for att in attachments:
                    if att.get('type') == 'image':
                        original_filename = att.get('filename', 'image.png')
                        print(f"🖼️ [Phase 37] Processing image: {original_filename}")

                        try:
                            # Extract base64 data from data URL
                            data_url = att.get('data', '')
                            if not data_url:
                                raise ValueError("No image data provided")

                            # Parse data URL format: data:image/png;base64,iVBORw0KG...
                            if ',' in data_url:
                                header, encoded = data_url.split(',', 1)
                                mime_type = header.split(':')[1].split(';')[0] if ':' in header else att.get('mime', 'image/png')
                            else:
                                encoded = data_url
                                mime_type = att.get('mime', 'image/png')

                            print(f"  📊 MIME type: {mime_type}")
                            print(f"  📏 Base64 length: {len(encoded)} chars")

                            # Decode base64 to binary
                            image_bytes = base64.b64decode(encoded)
                            print(f"  💾 Decoded size: {len(image_bytes)} bytes ({len(image_bytes) / 1024:.1f} KB)")

                            # Generate unique filename with timestamp
                            ext_map = {
                                'image/png': '.png',
                                'image/jpeg': '.jpg',
                                'image/jpg': '.jpg',
                                'image/gif': '.gif',
                                'image/webp': '.webp'
                            }
                            ext = ext_map.get(mime_type, '.png')
                            timestamp_str = datetime.now().strftime('%Y%m%d_%H%M%S')
                            unique_id = str(uuid.uuid4())[:8]
                            filename = f"{timestamp_str}_{unique_id}{ext}"

                            # CRITICAL: Use explicitly constructed path, NOT ATTACHMENTS_DIR global
                            file_path = os.path.join(attach_dir, filename)
                            print(f"  📝 Target path: {file_path}")

                            # Write binary data to disk
                            with open(file_path, 'wb') as img_file:
                                img_file.write(image_bytes)

                            # Verify file was written
                            if not os.path.exists(file_path):
                                raise IOError(f"File write failed - file does not exist: {file_path}")

                            actual_size = os.path.getsize(file_path)
                            if actual_size != len(image_bytes):
                                raise IOError(f"File size mismatch: expected {len(image_bytes)}, got {actual_size}")

                            # CRITICAL: Store RELATIVE path for frontend (web-compatible)
                            relative_path = f"relay/attachments/{filename}"
                            print(f"  ✅ Saved successfully! Web path: {relative_path}")

                            # Store path and metadata (NO base64)
                            safe_attachments.append({
                                "type": "image",
                                "path": relative_path,  # RELATIVE path for web serving
                                "filename": original_filename,
                                "mime": mime_type,
                                "size": len(image_bytes)
                            })

                        except Exception as img_err:
                            error_msg = str(img_err)
                            print(f"❌ [Phase 37] Image save FAILED for {original_filename}: {error_msg}")
                            traceback.print_exc()

                            # Fallback: Save metadata with error note
                            safe_attachments.append({
                                "type": "image",
                                "filename": original_filename,
                                "mime": att.get('mime', 'image/png'),
                                "size": att.get('size', 0),
                                "note": f"[Save Failed: {error_msg}]"
                            })
                    else:
                        safe_attachments.append(att)

                new_history_item["attachments"] = safe_attachments
                print(f"✅ [Phase 37] Saved {len(safe_attachments)} attachment(s) to history")

            # Build content_parts for inline rendering (images at their pasted positions)
            raw_content_parts = data.get('content_parts')
            if raw_content_parts and isinstance(raw_content_parts, list):
                saved_parts = []
                img_idx = 0
                for cp in raw_content_parts:
                    if cp.get('type') == 'text':
                        saved_parts.append({'type': 'text', 'text': cp.get('text', '')})
                    elif cp.get('type') == 'image':
                        if attachments and img_idx < len(safe_attachments):
                            saved_parts.append({
                                'type': 'image',
                                'path': safe_attachments[img_idx].get('path', ''),
                                'filename': safe_attachments[img_idx].get('filename', 'image.png'),
                            })
                            img_idx += 1
                        else:
                            saved_parts.append({'type': 'image', 'path': '', 'filename': 'image.png'})
                new_history_item["content_parts"] = saved_parts
                print(f"✅ [Phase 37] Saved {len(saved_parts)} inline content_parts")
            history.append(new_history_item)

            save_chat_messages(chat_path, chat_uuid, history)
            sync_event = record_mutation(
                chat_file,
                "message_added",
                {"message": new_history_item},
                action_id=data.get("action_id"),
                device_name=data.get("device_name"),
                persist_dir=state.chats_dir,
            )

        print(f"✅ [/api/send] Message saved to {chat_file} (target: {target})")

        try:
            _heartbeat_target = str(target or data.get('agent_id') or '').strip()
            if _heartbeat_target:
                _heartbeat_project_root = state.get_active_project_root() if callable(getattr(state, 'get_active_project_root', None)) else state.active_project_root
                _heartbeat_service = get_heartbeat_service(_heartbeat_project_root, state.relay_dir, state.chats_dir, state.create_route_handler)
                request_user_preemption(_heartbeat_service, agent_id=_heartbeat_target, chat_file=chat_file, message_id=message_id)
        except Exception as preempt_err:
            print(f"⚠️ [/api/send] Heartbeat preemption hook failed (non-fatal): {preempt_err}")

        try:
            project_root = state.get_active_project_root() if callable(getattr(state, 'get_active_project_root', None)) else state.active_project_root
            project_id = state.get_project_id(project_root) if callable(getattr(state, 'get_project_id', None)) else None
            index_saved_user_message(
                project_root=project_root,
                relay_dir=state.relay_dir,
                chat_file=chat_file,
                message=new_history_item,
                project_id=project_id,
                chats_dir=state.chats_dir,
            )
        except Exception as index_err:
            print(f"⚠️ [/api/send] Session index write failed (non-fatal): {index_err}")

        # Broadcast user_message event to StreamBroker subscribers, so every
        # other open IDE window sees the message.
        source = data.get('source', 'desktop')
        try:
            from server.engine.stream_broker import StreamBroker
            broker = StreamBroker.get_instance()
            broker.broadcast_user_message(
                message=message,
                chat_file=chat_file,
                source=source,
                target=target,
            )
        except Exception as _broker_err:
            print(f"⚠️ [/api/send] Broker broadcast failed (non-fatal): {_broker_err}")

        send_turn_gate.turn_saved(chat_file, data)  # a follow-up's claim is done
        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        sent = {"status": "sent", "id": command_id, "message_id": message_id}
        if sync_event:
            sent["seq"] = sync_event.get("seq")
            if sync_event.get("action_id"):
                sent["action_id"] = sync_event["action_id"]
        handler.wfile.write(json.dumps(sent).encode('utf-8'))
        return True

    except Exception as e:
        print(f"❌ [/api/send] Error: {e}")
        traceback.print_exc()
        try:
            from server.chatsync import TurnGate
            if "chat_file" in locals() and chat_file:
                TurnGate.get_instance().end(chat_file)
        except Exception:
            pass
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
        return True


# ───────────────────────────────────────────────────────────────────
# POST /api/save_partial
# ───────────────────────────────────────────────────────────────────

def _post_save_partial(handler):
    """PHASE 35.1: Save partial AI response when user stops generation."""
    content_length = int(handler.headers['Content-Length'])
    post_data = handler.rfile.read(content_length)

    try:
        data = json.loads(post_data.decode('utf-8'))
        chat_file = data.get('chat', 'default.json')
        content = data.get('content', '')
        content_array = data.get('content_array', None)  # PHASE 35.4: Structured content
        agent_id = data.get('agent_id', 'AI')
        agent_name = data.get('agent_name', 'AI')
        model = data.get('model', agent_id)  # PHASE 35.7 (B6 FIX): Accept explicit model param

        # PHASE 35.4: Accept either content_array (preferred) or content string
        has_content = (content_array and len(content_array) > 0) or (content and content.strip())
        if not has_content:
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "No content to save"}).encode('utf-8'))
            return True

        # Sanitize chat file
        chat_file = os.path.basename(chat_file)
        if not chat_file.endswith('.json'): chat_file += '.json'
        chat_path = os.path.join(state.chats_dir, chat_file)

        # Create partial response message
        message_id = f"msg_{uuid.uuid4().hex[:12]}"

        # PHASE 35.4: Use structured content array if provided, else fallback to text
        if content_array and len(content_array) > 0:
            message_content = content_array
            content_len = sum(len(p.get('text', '')) for p in content_array if isinstance(p, dict))
        else:
            message_content = [{"type": "text", "text": content}]
            content_len = len(content)

        partial_message = {
            "id": message_id,
            "role": "assistant",
            "author": agent_name,
            "agent_id": agent_id,
            "content": message_content,
            "timestamp": datetime.now().isoformat(),
            "model": model,
            "partial": True  # Flag indicating this was stopped early
        }

        with _acquire_chat_lock(chat_path):
            chat_uuid, history = load_chat_messages(chat_path)
            history.append(partial_message)
            save_chat_messages(chat_path, chat_uuid, history)

        print(f"⏹️ [/api/save_partial] Saved {content_len} chars ({len(message_content)} parts) to {chat_file}")

        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"status": "saved", "message_id": message_id}).encode('utf-8'))
        return True

    except Exception as e:
        print(f"❌ [/api/save_partial] Error: {e}")
        traceback.print_exc()
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
        return True


# ───────────────────────────────────────────────────────────────────
# POST /api/broadcast
# ───────────────────────────────────────────────────────────────────

def _post_broadcast(handler):
    """Broadcast a message to both windsurf and antigravity queues."""
    content_length = int(handler.headers['Content-Length'])
    post_data = handler.rfile.read(content_length)

    try:
        data = json.loads(post_data.decode('utf-8'))
        message = data.get('message')
        chat_file = data.get('chat', 'default.json')

        chat_file = os.path.basename(chat_file)
        if not chat_file.endswith('.json'): chat_file += '.json'
        chat_path = os.path.join(state.chats_dir, chat_file)

        if not os.path.exists(chat_path):
            init_json_file(chat_path, [])

        if not message:
            handler.send_response(400)
            handler.end_headers()
            return True

        timestamp = datetime.now().isoformat()
        windsurf_id = str(uuid.uuid4())[:8]
        antigravity_id = str(uuid.uuid4())[:8]

        # Add to BOTH command queues
        for queue_file, cmd_id in [(state.windsurf_queue, windsurf_id), (state.antigravity_queue, antigravity_id)]:
            with open(queue_file, 'r', encoding='utf-8-sig') as f:
                queue_data = json.load(f)

            new_command = {
                "id": cmd_id,
                "command": message,
                "processed": False,
                "timestamp": timestamp,
                "chat_context": chat_file
            }
            queue_data['commands'].append(new_command)

            with open(queue_file, 'w', encoding='utf-8') as f:
                json.dump(queue_data, f, indent=2)

        # Add to Chat History (2 entries, one per target)
        with _acquire_chat_lock(chat_path):
            chat_uuid, history = load_chat_messages(chat_path)

            for target in ['windsurf', 'antigravity']:
                new_history_item = {
                    "sender": "User",
                    "message": message,
                    "timestamp": timestamp,
                    "target": target,
                    "broadcast": True
                }
                history.append(new_history_item)

            save_chat_messages(chat_path, chat_uuid, history)

        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({
            "status": "broadcast",
            "ids": {"windsurf": windsurf_id, "antigravity": antigravity_id}
        }).encode('utf-8'))
        return True

    except Exception as e:
        print(f"Error processing broadcast: {e}")
        handler.send_response(500)
        handler.end_headers()
        return True


# ───────────────────────────────────────────────────────────────────
# POST /api/chat/dismiss-error
# Sprint 12.7 Failure-Persistence: dismiss-button backing.
# ───────────────────────────────────────────────────────────────────

def _post_dismiss_error(handler):
    """Remove a role='error' chat-history entry by id.

    Sprint 12.7 Failure-Persistence dismiss-button backing. The frontend
    posts here when the user clicks Dismiss on a persisted error card;
    the handler removes the entry from disk so subsequent pollHistory
    rebuilds do not re-mount the dismissed card. Without this, the
    error entry survives the dismiss + page reload cycle and the card
    re-appears (the bug LA reported 2026-05-22 after the initial
    hotfix-omega persistence landing).

    Request body: ``{"chat": "<chat-file>", "msg_id": "<entry-id>"}``
    Response: ``{"ok": True, "removed": <bool>}`` -- ``removed`` is
    False when the entry was not found (idempotent re-dismiss).

    Safety: ``_delete_error_entry`` only removes entries where
    role == 'error'. A request with a msg_id matching a non-error
    entry is a no-op (returns removed=False); this surface cannot
    be repurposed for arbitrary entry deletion.
    """
    try:
        content_length = int(handler.headers.get('Content-Length', '0') or '0')
        post_data = handler.rfile.read(content_length) if content_length else b''
        data = json.loads(post_data.decode('utf-8')) if post_data else {}

        chat_file = data.get('chat', 'default.json')
        msg_id = data.get('msg_id', '')
        if not msg_id:
            return send_json_error(handler, 400, "missing_field", "msg_id is required")

        chat_file = os.path.basename(chat_file)
        if not chat_file.endswith('.json'):
            chat_file += '.json'
        chat_path = os.path.join(state.chats_dir, chat_file)

        from pathlib import Path as _Path
        from server.routes.chat_history_writer import _delete_error_entry
        removed = _delete_error_entry(_Path(chat_path), msg_id)

        return send_json_response(handler, {"ok": True, "removed": removed})
    except Exception as exc:
        print(f"Error processing /api/chat/dismiss-error: {exc}")
        traceback.print_exc()
        return send_json_error(handler, 500, "internal_error", str(exc))
