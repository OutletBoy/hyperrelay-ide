import json
import traceback
from pathlib import Path

from server.engine.tool_boundary_persistence import get_durable_staging_area
from server.routes.shared_state import state


def _get_staging_status(handler, query):
    try:
        session_id = query.get('session_id', [None])[0]
        if not session_id:
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"ok": False, "error": "Missing session_id"}).encode('utf-8'))
            return True
        project_root = state.get_active_project_root()
        staging = get_durable_staging_area(state.relay_dir, session_id, Path(project_root))
        pending = staging.get_pending_changes()
        pending_files = [c.filepath for c in pending]
        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({
            "ok": True,
            "pending_count": len(pending),
            "pending_files": pending_files,
        }).encode('utf-8'))
    except Exception as e:
        print(f"⚠️ GET /api/staging/status error: {e}")
        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        # Return ok:False so the frontend knows this is an error, not an empty session.
        # Returning ok:True with pending_files:[] was falsely triggering markAutoAccepted.
        handler.wfile.write(json.dumps({
            "ok": False,
            "error": str(e),
            "pending_count": 0,
            "pending_files": [],
        }).encode('utf-8'))
    return True


def _get_staging_file_content(handler, query):
    handler.send_response(200)
    handler.send_header('Content-type', 'application/json')
    handler.end_headers()
    try:
        session_id = query.get('session_id', [None])[0]
        filepath = query.get('filepath', [None])[0]
        if not session_id or not filepath:
            handler.wfile.write(json.dumps({"ok": False, "error": "Missing session_id or filepath parameter"}).encode('utf-8'))
            return True
        project_root = state.get_active_project_root()
        staging = get_durable_staging_area(state.relay_dir, session_id, Path(project_root))
        change = staging.get_change(filepath)
        if not change:
            handler.wfile.write(json.dumps({"ok": False, "error": "No staged change found for this file"}).encode('utf-8'))
            return True
        handler.wfile.write(json.dumps({
            "ok": True,
            "filepath": change.filepath,
            "change_type": change.change_type,
            "original_content": change.original_content or '',
            "staged_content": change.staged_content or '',
            "stats": change.stats,
            "diff_data": change.diff_data,
        }).encode('utf-8'))
    except Exception as e:
        print(f"❌ [Phase 30.5] GET /api/staging/file-content error: {e}")
        traceback.print_exc()
        handler.wfile.write(json.dumps({"ok": False, "error": str(e)}).encode('utf-8'))
    return True


def _get_staging_list(handler, query):
    handler.send_response(200)
    handler.send_header('Content-type', 'application/json')
    handler.end_headers()
    try:
        session_id = query.get('session_id', [None])[0]
        if not session_id:
            handler.wfile.write(json.dumps({"ok": False, "error": "Missing session_id parameter"}).encode('utf-8'))
            return True
        project_root = state.get_active_project_root()
        staging = get_durable_staging_area(state.relay_dir, session_id, Path(project_root))
        pending = staging.get_pending_changes()
        changes = []
        for c in pending:
            changes.append({
                "filepath": c.filepath,
                "change_type": c.change_type,
                "status": c.status.value if hasattr(c.status, 'value') else str(c.status),
                "stats": c.stats,
                "diff_data": c.diff_data,
                "tool_name": c.tool_name,
                "created_at": c.created_at,
            })
        handler.wfile.write(json.dumps({
            "ok": True,
            "session_id": session_id,
            "changes": changes,
            "pending_count": len(changes),
        }).encode('utf-8'))
    except Exception as e:
        print(f"❌ [Phase 29] GET /api/staging error: {e}")
        traceback.print_exc()
        handler.wfile.write(json.dumps({"ok": False, "error": str(e)}).encode('utf-8'))
    return True
