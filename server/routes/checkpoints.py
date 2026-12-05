"""
T7.2 Route Handlers — Checkpoints

Handles: /api/checkpoints/list, /api/checkpoints/get, /api/checkpoints/edit,
         /api/checkpoints/regenerate, /api/checkpoints/undo, /api/checkpoints/<N>

2 GET + 5 POST = 7 endpoints
"""

import json
import os
import asyncio
import traceback
from datetime import datetime

from server.engine.context_engine.mutation_tombstones import build_checkpoint_undo_tombstone
from server.routes.chat_helpers import compute_chat_revision_hash, get_current_workspace_id, persist_mutation_tombstone, resolve_chat_for_message_id
from server.routes.shared_state import state


# ═══════════════════════════════════════════════════════════════════
# GET handlers
# ═══════════════════════════════════════════════════════════════════

def handle_get(handler, path, query):
    """Handle GET requests for checkpoint endpoints.
    Returns True if handled, False to fall through."""
    if path == '/api/checkpoints/list':
        return _get_checkpoints_list(handler)
    elif path.startswith('/api/checkpoints/'):
        return _get_checkpoint_by_number(handler, path)
    return False


# ═══════════════════════════════════════════════════════════════════
# POST handlers
# ═══════════════════════════════════════════════════════════════════

def handle_post(handler, path):
    """Handle POST requests for checkpoint endpoints.
    Returns True if handled, False to fall through."""
    if path == '/api/checkpoints/edit':
        return _post_checkpoint_edit(handler)
    elif path == '/api/checkpoints/regenerate':
        return _post_checkpoint_regenerate(handler)
    elif path == '/api/checkpoints/list':
        return _post_checkpoints_list(handler)
    elif path == '/api/checkpoints/get':
        return _post_checkpoint_get(handler)
    elif path == '/api/checkpoints/undo':
        return _post_checkpoint_undo(handler)
    return False


# ───────────────────────────────────────────────────────────────────
# Helpers
# ───────────────────────────────────────────────────────────────────

def _get_summarization_manager(chat_file='default.json'):
    """Instantiate a SummarizationManager (CheckpointManager alias)."""
    from server.engine.checkpoint_manager import CheckpointManager as SummarizationManager
    return SummarizationManager(
        state.get_active_project_root(),
        model="gemini-2.0-flash-exp",
        chat_file=chat_file,
    )


# ───────────────────────────────────────────────────────────────────
# GET /api/checkpoints/list
# ───────────────────────────────────────────────────────────────────

def _get_checkpoints_list(handler):
    """List all checkpoints for current workspace."""
    handler.send_response(200)
    handler.send_header('Content-type', 'application/json')
    handler.end_headers()

    try:
        project_root = state.get_active_project_root()
        checkpoints_dir = os.path.join(project_root, '.pinpals', 'checkpoints')
        checkpoints = []

        if os.path.exists(checkpoints_dir):
            for f in os.listdir(checkpoints_dir):
                if f.startswith('checkpoint_') and f.endswith('.json'):
                    cp_path = os.path.join(checkpoints_dir, f)
                    try:
                        with open(cp_path, 'r', encoding='utf-8') as cpf:
                            data = json.load(cpf)
                            checkpoints.append({
                                "number": data.get("checkpoint_number", 0),
                                "timestamp": data.get("timestamp", ""),
                                "message_count": data.get("message_count", 0),
                                "goal": (data.get("goal", "") or "")[:100]
                            })
                    except Exception:
                        pass

        # Sort by checkpoint number descending (newest first)
        checkpoints.sort(key=lambda x: x["number"], reverse=True)
        handler.wfile.write(json.dumps(checkpoints).encode('utf-8'))
        print(f"📦 [Context Wheel] Listed {len(checkpoints)} checkpoints")
    except Exception as e:
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))

    return True


# ───────────────────────────────────────────────────────────────────
# GET /api/checkpoints/<N>
# ───────────────────────────────────────────────────────────────────

def _get_checkpoint_by_number(handler, path):
    """Get single checkpoint content by number."""
    try:
        # Extract checkpoint number from path: /api/checkpoints/5 -> 5
        parts = path.split('/')
        checkpoint_num = int(parts[-1]) if parts[-1].isdigit() else None

        if checkpoint_num is None:
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "Invalid checkpoint number"}).encode('utf-8'))
            return True

        project_root = state.get_active_project_root()
        cp_path = os.path.join(project_root, '.pinpals', 'checkpoints', f'checkpoint_{checkpoint_num}.json')

        if os.path.exists(cp_path):
            handler.send_response(200)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            with open(cp_path, 'r', encoding='utf-8') as f:
                handler.wfile.write(f.read().encode('utf-8'))
            print(f"📦 [Context Wheel] Returned checkpoint {checkpoint_num}")
        else:
            handler.send_response(404)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "Checkpoint not found"}).encode('utf-8'))
    except Exception as e:
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))

    return True


# ───────────────────────────────────────────────────────────────────
# POST /api/checkpoints/edit
# ───────────────────────────────────────────────────────────────────

def _post_checkpoint_edit(handler):
    """Edit/update a checkpoint manifest."""
    try:
        content_length = int(handler.headers.get('Content-Length', 0))
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8')) if post_data else {}

        chat_file = data.get('chat', 'default.json')
        checkpoint_number = data.get('checkpoint_number', 1)
        new_manifest = data.get('manifest', '')

        if not new_manifest:
            raise ValueError("Manifest content required")

        mgr = _get_summarization_manager(chat_file)

        # Find and update the checkpoint
        checkpoint_path = mgr.checkpoints_dir / f"checkpoint_{checkpoint_number}.json"
        if checkpoint_path.exists():
            checkpoint_data = json.loads(checkpoint_path.read_text())
            checkpoint_data['manifest'] = new_manifest
            checkpoint_data['edited_at'] = datetime.now().isoformat()
            checkpoint_path.write_text(json.dumps(checkpoint_data, indent=2))

            # Also update current manifest in state if this is the latest
            if checkpoint_number == mgr.state.get('current_checkpoint', 0):
                mgr.state['current_manifest'] = new_manifest
                mgr._save_state()

            handler.send_response(200)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"success": True}).encode('utf-8'))
        else:
            raise FileNotFoundError(f"Checkpoint {checkpoint_number} not found")
        return True

    except Exception as e:
        print(f"[Checkpoint Edit] Error: {e}")
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
        return True


# ───────────────────────────────────────────────────────────────────
# POST /api/checkpoints/regenerate
# ───────────────────────────────────────────────────────────────────

def _post_checkpoint_regenerate(handler):
    """Re-run SRE agent to regenerate a checkpoint manifest."""
    try:
        content_length = int(handler.headers.get('Content-Length', 0))
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8')) if post_data else {}

        chat_file = data.get('chat', 'default.json')
        chat_file = os.path.basename(chat_file)
        if not chat_file.endswith('.json'):
            chat_file += '.json'
        checkpoint_number = data.get('checkpoint_number', 1)

        mgr = _get_summarization_manager(chat_file)

        # Find the checkpoint
        checkpoint_path = mgr.checkpoints_dir / f"checkpoint_{checkpoint_number}.json"
        if not checkpoint_path.exists():
            raise FileNotFoundError(f"Checkpoint {checkpoint_number} not found")

        checkpoint_data = json.loads(checkpoint_path.read_text())
        # Try both key names (raw_messages is the actual key used)
        archived_messages = checkpoint_data.get('raw_messages', checkpoint_data.get('archived_messages', []))
        goal = checkpoint_data.get('goal', 'Continue user task')

        # Re-run SRE agent
        from server.engine.sre_agent import SREAgent, extract_facts
        sre = SREAgent()
        facts = extract_facts(archived_messages)

        new_manifest = asyncio.run(sre.generate_manifest(
            archived_messages,
            None,  # No previous manifest - fresh generation
            goal,
            facts,
            checkpoint_number,
            active_model_name=getattr(mgr, 'model', None)
        ))

        # Update checkpoint with new manifest
        checkpoint_data['manifest'] = new_manifest
        checkpoint_data['regenerated_at'] = datetime.now().isoformat()
        checkpoint_path.write_text(json.dumps(checkpoint_data, indent=2))

        # Update state if this is the current checkpoint
        if checkpoint_number == mgr.state.get('current_checkpoint', 0):
            mgr.state['current_manifest'] = new_manifest
            mgr._save_state()

        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({
            "success": True,
            "new_manifest": new_manifest[:500] + '...' if len(new_manifest) > 500 else new_manifest
        }).encode('utf-8'))
        return True

    except Exception as e:
        print(f"[Checkpoint Regenerate] Error: {e}")
        traceback.print_exc()
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
        return True


# ───────────────────────────────────────────────────────────────────
# POST /api/checkpoints/list (per-chat summarization checkpoints)
# ───────────────────────────────────────────────────────────────────

def _post_checkpoints_list(handler):
    """Returns list of summarization checkpoints for specific chat."""
    try:
        content_length = int(handler.headers.get('Content-Length', 0))
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8')) if post_data else {}

        chat_file = data.get('chat', 'default.json')
        chat_file = os.path.basename(chat_file)
        if not chat_file.endswith('.json'):
            chat_file += '.json'

        summarization_mgr = _get_summarization_manager(chat_file)
        checkpoints = summarization_mgr.list_checkpoints()

        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps(checkpoints).encode('utf-8'))
        return True

    except Exception as e:
        print(f"[Checkpoints API] Error: {e}")
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e), "code": "INTERNAL_ERROR"}).encode('utf-8'))
        return True


# ───────────────────────────────────────────────────────────────────
# POST /api/checkpoints/get (per-chat checkpoint content)
# ───────────────────────────────────────────────────────────────────

def _post_checkpoint_get(handler):
    """Returns a specific summarization checkpoint's content."""
    try:
        content_length = int(handler.headers.get('Content-Length', 0))
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8')) if post_data else {}

        chat_file = data.get('chat', 'default.json')
        chat_file = os.path.basename(chat_file)
        if not chat_file.endswith('.json'):
            chat_file += '.json'
        checkpoint_num = int(data.get('checkpoint', 1))

        summarization_mgr = _get_summarization_manager(chat_file)

        checkpoint = summarization_mgr.read_checkpoint(checkpoint_num)
        if checkpoint:
            handler.send_response(200)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps(checkpoint).encode('utf-8'))
            return True
        else:
            handler.send_response(404)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({
                "error": "Checkpoint not found",
                "code": "CHECKPOINT_NOT_FOUND"
            }).encode('utf-8'))
            return True

    except Exception as e:
        print(f"[Checkpoints API] Error: {e}")
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e), "code": "INTERNAL_ERROR"}).encode('utf-8'))
        return True


# ───────────────────────────────────────────────────────────────────
# POST /api/checkpoints/undo
# ───────────────────────────────────────────────────────────────────

def _post_checkpoint_undo(handler):
    """Phase 27: Granular Undo - Revert a specific file from a specific message."""
    try:
        content_length = int(handler.headers['Content-Length'])
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8'))

        message_id = data.get('message_id')
        file_path = data.get('file_path')

        if not message_id or not file_path:
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "Missing message_id or file_path"}).encode('utf-8'))
            return True

        print(f"🎯 [Phase 27] Granular undo request: {file_path} from message {message_id[:16]}...")

        # Get checkpoint manager and perform granular revert
        checkpoint_manager = state.get_checkpoint_manager(state.get_active_project_root())
        success, msg = checkpoint_manager.revert_specific_file(message_id, file_path)

        if success:
            chat_file = data.get('chat') or resolve_chat_for_message_id(message_id)
            if chat_file:
                try:
                    persist_mutation_tombstone(
                        chat_file,
                        build_checkpoint_undo_tombstone(
                            workspace_id=get_current_workspace_id(),
                            chat_file=chat_file,
                            message_id=message_id,
                            file_path=file_path,
                        ),
                        message_revision_hash=compute_chat_revision_hash(chat_file),
                    )
                except Exception as tombstone_err:
                    print(f"⚠️ [Phase 27] Checkpoint undo tombstone persistence failed: {tombstone_err}")
            print(f"✅ [Phase 27] Granular undo successful: {msg}")
            handler.send_response(200)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({
                "status": "success",
                "message": msg,
                "reverted_path": file_path
            }).encode('utf-8'))
        else:
            print(f"❌ [Phase 27] Granular undo failed: {msg}")
            handler.send_response(500)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({
                "status": "error",
                "error": msg
            }).encode('utf-8'))

    except Exception as e:
        print(f"❌ [Phase 27] Granular undo error: {e}")
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))

    return True
