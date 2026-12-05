"""
T7.2 Route Handlers — Staging Area

Handles: /api/staging/status, /api/staging/file-content, /api/staging/*,
         /api/staging/accept, /api/staging/reject, /api/staging/restage

3 GET + 3 POST = 6 endpoints
"""

import json
import os
import traceback

from server.routes.chat_helpers import persist_rejected_staged_change_tombstone, resolve_chat_for_session
from server.routes.staging_queries import _get_staging_file_content, _get_staging_list, _get_staging_status
from server.routes.staging_heartbeat import record_heartbeat_staging_accept
from server.routes.shared_state import state
from server.engine.tool_boundary_persistence import get_durable_staging_area, persist_staging_snapshot
from server.core.chat_io import load_chat_messages, save_chat_messages
from server.engine_rebuild.chat_file_lock import acquire as _acquire_chat_lock


# ═══════════════════════════════════════════════════════════════════
# GET handlers
# ═══════════════════════════════════════════════════════════════════

def handle_get(handler, path, query):
    """Handle GET requests for staging endpoints.
    Returns True if handled, False to fall through."""
    # More-specific paths first
    if path == '/api/staging/status':
        return _get_staging_status(handler, query)
    elif path == '/api/staging/file-content':
        return _get_staging_file_content(handler, query)
    elif path.startswith('/api/staging'):
        return _get_staging_list(handler, query)
    return False


# ═══════════════════════════════════════════════════════════════════
# POST handlers
# ═══════════════════════════════════════════════════════════════════

def handle_post(handler, path):
    """Handle POST requests for staging endpoints.
    Returns True if handled, False to fall through."""
    if path == '/api/staging/accept':
        return _post_staging_accept(handler)
    elif path == '/api/staging/reject':
        return _post_staging_reject(handler)
    elif path == '/api/staging/restage':
        return _post_staging_restage(handler)
    return False


# ───────────────────────────────────────────────────────────────────
# Chat JSON staged-flag patcher
# ───────────────────────────────────────────────────────────────────

def _patch_chat_staged_flags(chat_file, accepted_call_ids, undo_meta_by_call_id=None):
    """
    After staging accept, update the chat JSON to set staged=false on matching
    tool_result content parts. This ensures the source of truth reflects the
    accepted state so page refreshes render widgets correctly without needing
    fragile localStorage reconciliation.

    Args:
        chat_file: Chat filename (e.g. 'default.json')
        accepted_call_ids: List of call_ids (tool_use_ids) that were accepted
        undo_meta_by_call_id: Optional dict mapping call_id -> {resolved_path, checkpoint_msg_id}
    """
    if not chat_file or not accepted_call_ids:
        return

    chats_dir = state.chats_dir
    if not chats_dir:
        return

    chat_file = os.path.basename(chat_file)
    if not chat_file.endswith('.json'):
        chat_file += '.json'
    chat_path = os.path.join(chats_dir, chat_file)

    if not os.path.exists(chat_path):
        return

    undo_meta = undo_meta_by_call_id or {}
    accepted_set = set(accepted_call_ids)
    patched = False

    try:
        with _acquire_chat_lock(chat_path):
            chat_uuid, history = load_chat_messages(chat_path)

            for msg in history:
                content = msg.get('content')
                if not isinstance(content, list):
                    continue
                for part in content:
                    if not isinstance(part, dict):
                        continue
                    if part.get('type') != 'tool_result':
                        continue
                    part_call_id = part.get('tool_use_id', '')
                    if part_call_id and part_call_id in accepted_set and part.get('staged'):
                        part['staged'] = False
                        meta = undo_meta.get(part_call_id, {})
                        if meta.get('resolved_path'):
                            part['accepted_resolved_path'] = meta['resolved_path']
                        if meta.get('checkpoint_msg_id'):
                            part['accepted_checkpoint_msg_id'] = meta['checkpoint_msg_id']
                        patched = True

            if patched:
                save_chat_messages(chat_path, chat_uuid, history)
                print(f"\u2705 [Staging] Patched chat JSON: {len(accepted_set)} call_id(s) staged=false in {chat_file}")
    except Exception as e:
        print(f"\u26a0\ufe0f [Staging] Failed to patch chat JSON staged flags: {e}")


# ───────────────────────────────────────────────────────────────────
# POST /api/staging/accept
# ───────────────────────────────────────────────────────────────────

def _post_staging_accept(handler):
    """Accept staged file changes (single or all)."""
    try:
        content_length = int(handler.headers.get('Content-Length', 0))
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8'))
        session_id = data.get('session_id')
        filepath = data.get('filepath')  # None = accept all

        if not session_id:
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"ok": False, "error": "Missing session_id"}).encode('utf-8'))
            return True

        from pathlib import Path
        project_root = state.get_active_project_root()
        staging = get_durable_staging_area(state.relay_dir, session_id, Path(project_root), checkpoint_manager=state.get_checkpoint_manager(project_root))
        call_id = data.get('call_id', '')
        chat_file = data.get('chat', '')  # Optional: patch chat JSON staged flag
        accepted_records = []

        if filepath:
            _pre_change = staging.get_change(call_id) if call_id else None
            if not _pre_change:
                _pre_change = staging.get_change(filepath)
            _undo_resolved = _pre_change.absolute_path if _pre_change else ''
            _undo_tool_call_id = _pre_change.tool_call_id if _pre_change else ''
            ok, msg, _absorbed_ids = staging.accept(filepath, call_id=call_id)
            if ok and chat_file:
                _ids_to_patch = ([call_id] if call_id else []) + _absorbed_ids
                _meta_to_patch = {
                    cid: {'resolved_path': _undo_resolved, 'checkpoint_msg_id': _undo_tool_call_id}
                    for cid in _ids_to_patch if cid
                }
                if _ids_to_patch:
                    _patch_chat_staged_flags(chat_file, [c for c in _ids_to_patch if c], _meta_to_patch)
            if ok:
                accepted_records = [{
                    "filepath": filepath,
                    "resolved_path": _undo_resolved,
                    "checkpoint_msg_id": _undo_tool_call_id,
                    "call_id": call_id or _undo_tool_call_id,
                }]
            handler.send_response(200 if ok else 400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({
                "ok": ok,
                "message": msg,
                "accepted_count": 1 if ok else 0,
                "pending_count": staging.get_pending_count(),
                "resolved_path": _undo_resolved,
                "checkpoint_msg_id": _undo_tool_call_id,
            }).encode('utf-8'))
        else:
            count, undo_map, undo_map_by_call_id, accepted_records, errors = staging.accept_all_with_metadata()

            accepted_files = []
            _seen_files = set()
            for rec in accepted_records:
                fp = rec.get('filepath')
                if fp and fp not in _seen_files:
                    _seen_files.add(fp)
                    accepted_files.append(fp)

            # Patch chat JSON for all accepted call_ids
            if chat_file and undo_map_by_call_id:
                _undo_meta = {}
                for cid, meta in undo_map_by_call_id.items():
                    _undo_meta[cid] = {
                        'resolved_path': meta.get('resolved_path', ''),
                        'checkpoint_msg_id': meta.get('checkpoint_msg_id', ''),
                    }
                _patch_chat_staged_flags(chat_file, list(undo_map_by_call_id.keys()), _undo_meta)

            handler.send_response(200)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({
                "ok": True,
                "message": f"Accepted {count} file(s)",
                "accepted_count": count,
                "accepted_files": accepted_files,
                "accepted_records": accepted_records,
                "errors": errors,
                "pending_count": staging.get_pending_count(),
                "undo_map": undo_map,
                "undo_map_by_call_id": undo_map_by_call_id,
            }).encode('utf-8'))

        if accepted_records:
            try:
                record_heartbeat_staging_accept(
                    project_root=project_root,
                    relay_dir=state.relay_dir,
                    chats_dir=state.chats_dir,
                    route_handler_factory=state.create_route_handler,
                    session_id=session_id,
                    chat_file=chat_file,
                    accepted_records=accepted_records,
                )
            except Exception as heartbeat_err:
                print(f"⚠️ [Heartbeat] Failed to record staging accept in ledger: {heartbeat_err}")

        persist_staging_snapshot(session_id, staging, relay_dir=state.relay_dir)
        print(f"✅ [Phase 29] Accept: filepath={filepath}, session={session_id}, pending={staging.get_pending_count()}")

    except Exception as e:
        print(f"❌ [Phase 29] POST /api/staging/accept error: {e}")
        traceback.print_exc()
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"ok": False, "error": str(e)}).encode('utf-8'))

    return True


# ───────────────────────────────────────────────────────────────────
# POST /api/staging/reject
# ───────────────────────────────────────────────────────────────────

def _post_staging_reject(handler):
    """Reject staged file changes (single or all)."""
    try:
        content_length = int(handler.headers.get('Content-Length', 0))
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8'))
        session_id = data.get('session_id')
        filepath = data.get('filepath')  # None = reject all

        if not session_id:
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"ok": False, "error": "Missing session_id"}).encode('utf-8'))
            return True

        from pathlib import Path
        project_root = state.get_active_project_root()
        staging = get_durable_staging_area(state.relay_dir, session_id, Path(project_root), checkpoint_manager=state.get_checkpoint_manager(project_root))

        call_id = data.get('call_id', '')
        chat_file = data.get('chat') or resolve_chat_for_session(session_id)

        if filepath:
            ok, msg = staging.reject(filepath, call_id=call_id)
            if ok and chat_file:
                try:
                    persist_rejected_staged_change_tombstone(chat_file, filepath, call_id=call_id)
                except Exception as tombstone_err:
                    print(f"⚠️ [Phase 29] Reject tombstone persistence failed: {tombstone_err}")
            handler.send_response(200 if ok else 400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({
                "ok": ok,
                "message": msg,
                "rejected_count": 1 if ok else 0,
                "pending_count": staging.get_pending_count(),
            }).encode('utf-8'))
        else:
            count, rejected, errors = staging.reject_all()
            handler.send_response(200)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({
                "ok": True,
                "message": f"Rejected {count} file(s)",
                "rejected_count": count,
                "rejected_files": rejected,
                "errors": errors,
                "pending_count": staging.get_pending_count(),
            }).encode('utf-8'))

        persist_staging_snapshot(session_id, staging, relay_dir=state.relay_dir)
        print(f"✗ [Phase 29] Reject: filepath={filepath}, session={session_id}, pending={staging.get_pending_count()}")

    except Exception as e:
        print(f"❌ [Phase 29] POST /api/staging/reject error: {e}")
        traceback.print_exc()
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"ok": False, "error": str(e)}).encode('utf-8'))

    return True


# ───────────────────────────────────────────────────────────────────
# POST /api/staging/restage
# ───────────────────────────────────────────────────────────────────

def _post_staging_restage(handler):
    """Restore a previously rejected staged file back to pending review."""
    try:
        content_length = int(handler.headers.get('Content-Length', 0))
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8'))
        session_id = data.get('session_id')
        filepath = data.get('filepath')

        if not session_id or not filepath:
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"ok": False, "error": "Missing session_id or filepath"}).encode('utf-8'))
            return True

        from pathlib import Path
        project_root = state.get_active_project_root()
        staging = get_durable_staging_area(state.relay_dir, session_id, Path(project_root), checkpoint_manager=state.get_checkpoint_manager(project_root))

        call_id = data.get('call_id', '')
        ok, msg = staging.restage(filepath, call_id=call_id)

        handler.send_response(200 if ok else 400)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({
            "ok": ok,
            "message": msg,
            "pending_count": staging.get_pending_count(),
        }).encode('utf-8'))

        persist_staging_snapshot(session_id, staging, relay_dir=state.relay_dir)
        print(f"↻ [Phase 29] Restage: filepath={filepath}, session={session_id}, pending={staging.get_pending_count()}")

    except Exception as e:
        print(f"❌ [Phase 29] POST /api/staging/restage error: {e}")
        traceback.print_exc()
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"ok": False, "error": str(e)}).encode('utf-8'))

    return True
