"""
T7.2 Route Handlers — Artifacts

Handles: /api/artifacts (GET), /api/artifact/toggle (POST)
1 GET + 1 POST = 2 endpoints
"""

import json
import os
import hashlib
import re

from server.routes.shared_state import state
from server.routes.handler_utils import send_json_response, send_json_error


# ═══════════════════════════════════════════════════════════════════
# GET handlers
# ═══════════════════════════════════════════════════════════════════

def handle_get(handler, path, query):
    """Handle GET requests for artifact endpoints.
    Returns True if handled, False to fall through."""
    if path == '/api/artifacts':
        return _get_artifacts(handler, query)
    return False


def _get_artifacts(handler, query):
    """GET /api/artifacts — List artifacts for a chat using ArtifactManager."""
    chat_file = query.get('chat', ['default.json'])[0]

    # Compute chat_id using same algorithm as ToolExecutor
    base_name = os.path.splitext(os.path.basename(chat_file))[0]
    safe_name = re.sub(r'[^a-zA-Z0-9_-]', '_', base_name) or 'default'
    hash_suffix = hashlib.md5(chat_file.encode()).hexdigest()[:8]
    chat_id = f"{safe_name}_{hash_suffix}"

    try:
        from server.engine.artifacts import get_artifact_manager
        mgr = get_artifact_manager(state.get_active_project_root(), chat_id)
        artifacts = mgr.list_artifacts_for_ui()

        send_json_response(handler, {'artifacts': artifacts, 'chat_id': chat_id})
    except Exception as e:
        print(f"[Artifacts] Error: {e}")
        send_json_error(handler, str(e))
    return True


# ═══════════════════════════════════════════════════════════════════
# POST handlers
# ═══════════════════════════════════════════════════════════════════

def handle_post(handler, path):
    """Handle POST requests for artifact endpoints.
    Returns True if handled, False to fall through."""
    if path == '/api/artifact/toggle':
        return _post_artifact_toggle(handler)
    return False


def _post_artifact_toggle(handler):
    """POST /api/artifact/toggle — Toggle checkbox in artifact file."""
    try:
        content_length = int(handler.headers['Content-Length'])
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8'))

        file_path = data.get('path', '')
        line_number = data.get('line', 0)  # 1-indexed line number

        if not file_path or not line_number:
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "Missing path or line number"}).encode('utf-8'))
            return True

        # Normalize path
        file_path = os.path.normpath(file_path)

        # Read file
        with open(file_path, 'r', encoding='utf-8') as f:
            lines = f.readlines()

        if line_number < 1 or line_number > len(lines):
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": f"Invalid line number: {line_number}"}).encode('utf-8'))
            return True

        # Toggle checkbox on specified line
        line = lines[line_number - 1]
        new_state = None

        if '- [ ]' in line:
            lines[line_number - 1] = line.replace('- [ ]', '- [x]', 1)
            new_state = 'checked'
        elif '- [x]' in line:
            lines[line_number - 1] = line.replace('- [x]', '- [ ]', 1)
            new_state = 'unchecked'
        elif '- [/]' in line:
            lines[line_number - 1] = line.replace('- [/]', '- [x]', 1)
            new_state = 'checked'
        else:
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "Line does not contain a checkbox"}).encode('utf-8'))
            return True

        # Write file back
        with open(file_path, 'w', encoding='utf-8') as f:
            f.writelines(lines)

        print(f"[Artifacts] Toggled checkbox at {file_path}:{line_number} -> {new_state}")

        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({
            "success": True,
            "new_state": new_state,
            "line": line_number
        }).encode('utf-8'))

    except FileNotFoundError:
        handler.send_response(404)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": "File not found"}).encode('utf-8'))
    except Exception as e:
        print(f"[Artifacts] Toggle error: {e}")
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
    return True
