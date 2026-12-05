"""
T7.2 Route Handlers -- Miscellaneous

Handles: /api/health (GET), /api/stats (GET),
         /api/project/ui-state (GET/POST), /api/project/recent, /api/project/folders (GET, project_folders.py),
         /api/relay/state, /api/server/restart, /api/ide/state,
         /api/project/switch, /api/project/open, /api/project/mkdir (project_folders.py),
         /api/upload_image, /api/snapshot, /api/track_edit (POST)

5 GET + 10 POST = 15 endpoints

See also: terminal.py, sre_prompts.py (split from misc for anti-monolith)
NOTE: /api/relay/trigger, /api/relay/trigger/stream remain in server.py for Phase 7.
"""

import json
import os
import sys
import base64
import uuid
import threading
import subprocess
import time
from collections import defaultdict
from datetime import datetime

from server.routes.shared_state import state
from server.routes import project_folders  # the project routes (phonefolder)
from server.core.chat_io import load_chat_messages, save_chat_messages
from server.engine_rebuild.chat_file_lock import acquire as _acquire_chat_lock


# ═══════════════════════════════════════════════════════════════════
# GET handlers
# ═══════════════════════════════════════════════════════════════════

def handle_get(handler, path, query):
    """Handle GET requests for miscellaneous endpoints.
    Returns True if handled, False to fall through."""
    if path == '/api/health':
        return _get_health(handler)
    if path == '/api/stats':
        return _get_stats(handler)
    if path == '/api/project/ui-state':
        return _get_ui_state(handler)
    if path == '/api/project/recent':
        return project_folders.get_recent_projects(handler)
    if path == '/api/project/folders':
        return project_folders.get_project_folders(handler, query)
    return False


# ═══════════════════════════════════════════════════════════════════
# POST handlers
# ═══════════════════════════════════════════════════════════════════

def handle_post(handler, path):
    """Handle POST requests for miscellaneous endpoints.
    Returns True if handled, False to fall through."""
    if path == '/api/relay/state':
        return _post_relay_state(handler)
    elif path == '/api/server/restart':
        return _post_server_restart(handler)
    elif path == '/api/ide/state':
        return _post_ide_state(handler)
    elif path == '/api/project/switch':
        return project_folders.post_project_switch(handler)
    elif path == '/api/project/ui-state':
        return _post_ui_state(handler)
    elif path == '/api/project/open':
        return project_folders.post_project_open(handler)
    elif path == '/api/project/mkdir':
        return project_folders.post_project_mkdir(handler)
    elif path == '/api/upload_image':
        return _post_upload_image(handler)
    elif path == '/api/snapshot':
        return _post_snapshot(handler)
    elif path == '/api/track_edit':
        return _post_track_edit(handler)
    return False


# ───────────────────────────────────────────────────────────────────
# GET /api/health — Server health check (T9.0 Watchdog target)
# ───────────────────────────────────────────────────────────────────

def _get_health(handler):
    """Minimal health probe for the T9.0 external watchdog.

    Returns 200 with ``{"status": "ok"}`` if the server is responsive.
    The watchdog pings this every 10 s; 3 consecutive failures trigger
    auto-revert + restart.
    """
    import json as _json
    payload = _json.dumps({
        "status": "ok",
        "uptime_seconds": int(time.time() - state.server_started_at)
            if hasattr(state, "server_started_at") and state.server_started_at else 0,
    }).encode("utf-8")
    handler.send_response(200)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(payload)))
    handler.end_headers()
    handler.wfile.write(payload)
    return True


# ───────────────────────────────────────────────────────────────────
# GET /api/stats — Outbound request statistics
# ───────────────────────────────────────────────────────────────────

def _get_stats(handler):
    """Return outbound request statistics."""
    handler.send_response(200)
    handler.send_header('Content-type', 'application/json')
    handler.end_headers()

    snap = state.get_outbound_stats_snapshot()
    now = snap["now"]
    events = snap["events"]
    min_cutoff = now - 60
    day_cutoff = now - 86400

    def _outbound_key(provider_type, model):
        return f"{provider_type or 'unknown'}:{model or 'unknown'}"

    def _count_since(cutoff_ts):
        by_key = defaultdict(int)
        err_by_key = defaultdict(int)
        by_chat = defaultdict(int)
        err_total = 0
        total_local = 0
        for e in events:
            ts = e.get('ts')
            if not isinstance(ts, (int, float)) or ts < cutoff_ts:
                continue
            key = _outbound_key(e.get('provider'), e.get('model'))
            by_key[key] += 1
            total_local += 1
            chat = e.get('chat') or ''
            if chat:
                by_chat[chat] += 1
            if e.get('ok') is False:
                err_total += 1
                err_by_key[key] += 1
        return {
            "all": total_local,
            "errors": err_total,
            "by_provider_model": dict(by_key),
            "errors_by_provider_model": dict(err_by_key),
            "by_chat": dict(by_chat),
        }

    last_60s = _count_since(min_cutoff)
    last_24h = _count_since(day_cutoff)

    payload = {
        "uptime_seconds": now - snap["server_started_at"],
        "outbound": {
            "buffer_size": len(events),
            "buffer_max": snap["buffer_max"],
            "totals": {
                "all": snap["total"],
                "errors": snap["total_errors"],
                "by_provider_model": snap["totals_by_key"],
                "errors_by_provider_model": snap["errors_by_key"],
            },
            "last_60s": last_60s,
            "last_24h": last_24h,
            "recent": events[-25:],
        }
    }
    handler.wfile.write(json.dumps(payload).encode('utf-8'))
    return True


# ───────────────────────────────────────────────────────────────────
# POST /api/relay/state
# ───────────────────────────────────────────────────────────────────

def _post_relay_state(handler):
    """Live Relay State Toggle — allows frontend to update relay state mid-chain."""
    try:
        content_length = int(handler.headers.get('Content-Length', 0))
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8'))
        enabled = data.get('enabled', True)

        if not isinstance(enabled, bool):
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"ok": False, "error": "enabled must be a boolean"}).encode('utf-8'))
            return True

        from server.engine.control_plane import set_relay_state
        project_root = state.get_active_project_root()
        applied = set_relay_state(
            state.relay_dir,
            state.port,
            enabled,
            project_root=project_root,
            require_bridge_running=False,
        )
        effective_enabled = bool(applied.get('relay', enabled))

        print(f"🔄 [Relay State] Live relay state updated: enabled={effective_enabled}")

        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"ok": True, "enabled": effective_enabled, "applied": applied}).encode('utf-8'))
    except Exception as e:
        print(f"❌ [Relay State] Error: {e}")
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"ok": False, "error": str(e)}).encode('utf-8'))
    return True


# ───────────────────────────────────────────────────────────────────
# POST /api/server/restart
# ───────────────────────────────────────────────────────────────────

def _post_server_restart(handler):
    """Controlled self-restart for remote administration."""
    try:
        content_length = int(handler.headers.get('Content-Length', 0))
        post_data = handler.rfile.read(content_length) if content_length > 0 else b'{}'
        data = json.loads(post_data.decode('utf-8')) if post_data else {}

        confirm_phrase = str(data.get('confirm_phrase', '')).strip()
        if confirm_phrase != 'RESTART_SERVER':
            handler.send_response(400)
            handler.send_header('Content-Type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({
                "ok": False,
                "error": "Explicit confirmation required: confirm_phrase='RESTART_SERVER'",
            }).encode('utf-8'))
            return True

        delay_ms_raw = data.get('delay_ms', 1500)
        try:
            delay_ms = int(delay_ms_raw)
        except Exception:
            delay_ms = 1500
        delay_ms = max(500, min(delay_ms, 15000))

        source = str(data.get('source', 'unknown') or 'unknown')

        # Find the main server script
        import __main__
        server_path = os.path.abspath(getattr(__main__, '__file__', 'server.py'))
        server_cwd = os.path.dirname(server_path)
        relaunch_cmd = [sys.executable, server_path]

        creation_flags = 0
        if os.name == 'nt':
            creation_flags = (
                getattr(subprocess, 'DETACHED_PROCESS', 0)
                | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
            )

        helper_code = (
            "import subprocess,time;"
            f"time.sleep({delay_ms / 1000.0});"
            f"subprocess.Popen({repr(relaunch_cmd)}, cwd={repr(server_cwd)}, "
            f"close_fds=True, creationflags={int(creation_flags)})"
        )

        subprocess.Popen(
            [sys.executable, '-c', helper_code],
            cwd=server_cwd,
            close_fds=True,
            creationflags=creation_flags,
        )

        try:
            from server.engine.stream_broker import StreamBroker
            broker = StreamBroker.get_instance()
            broker.broadcast_command_ack(
                command="server.restart",
                ok=True,
                source="api.server.restart",
                details={
                    "scheduled": True,
                    "delay_ms": delay_ms,
                    "requested_by": source,
                },
            )
        except Exception:
            pass

        handler.send_response(202)
        handler.send_header('Content-Type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({
            "ok": True,
            "status": "scheduled",
            "delay_ms": delay_ms,
        }).encode('utf-8'))

        def _exit_after_ack():
            time.sleep(0.8)
            os._exit(0)

        threading.Thread(target=_exit_after_ack, daemon=True).start()
    except Exception as e:
        handler.send_response(500)
        handler.send_header('Content-Type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"ok": False, "error": str(e)}).encode('utf-8'))
    return True


# ───────────────────────────────────────────────────────────────────
# POST /api/ide/state
# ───────────────────────────────────────────────────────────────────

def _post_ide_state(handler):
    """Persist IDE session state to relay/session_state.json."""
    try:
        content_length = int(handler.headers.get('Content-Length', 0))
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8'))

        from server.engine.control_plane import apply_state_patch
        project_root = state.get_active_project_root()
        updates = apply_state_patch(
            state.relay_dir,
            state.port,
            data,
            require_bridge_running=False,
            sync_relay_runtime=True,
            project_root=project_root,
        )

        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"ok": True, "applied": updates}).encode('utf-8'))
    except ValueError as e:
        handler.send_response(400)
        handler.send_header('Content-Type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"ok": False, "error": str(e)}).encode('utf-8'))
    except Exception as e:
        handler.send_response(500)
        handler.send_header('Content-Type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"ok": False, "error": str(e)}).encode('utf-8'))
    return True


# ───────────────────────────────────────────────────────────────────
# GET/POST /api/project/ui-state
# ───────────────────────────────────────────────────────────────────

def _get_ui_state(handler):
    """GET /api/project/ui-state -- read per-project UI state."""
    if state.needs_project:
        handler.send_response(503)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": "no project selected"}).encode('utf-8'))
        return True

    project_id = state.get_project_id(state.get_active_project_root())
    workspace_dir = state.get_workspace_dir(project_id)
    ui_state_path = os.path.join(workspace_dir, 'ui-state.json')

    if os.path.isfile(ui_state_path):
        try:
            with open(ui_state_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            handler.send_response(200)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps(data).encode('utf-8'))
        except Exception:
            handler.send_response(200)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(b'{}')
    else:
        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(b'{}')
    return True


def _post_ui_state(handler):
    """POST /api/project/ui-state -- update per-project UI state (shallow merge)."""
    if state.needs_project:
        handler.send_response(503)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": "no project selected"}).encode('utf-8'))
        return True

    content_length = int(handler.headers.get('Content-Length', 0))
    body = handler.rfile.read(content_length)
    try:
        updates = json.loads(body)
    except json.JSONDecodeError:
        handler.send_response(400)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": "invalid JSON"}).encode('utf-8'))
        return True

    project_id = state.get_project_id(state.get_active_project_root())
    workspace_dir = state.get_workspace_dir(project_id)
    ui_state_path = os.path.join(workspace_dir, 'ui-state.json')

    existing = {}
    if os.path.isfile(ui_state_path):
        try:
            with open(ui_state_path, 'r', encoding='utf-8') as f:
                existing = json.load(f)
        except (json.JSONDecodeError, OSError):
            pass

    existing.update(updates)

    try:
        with open(ui_state_path, 'w', encoding='utf-8') as f:
            json.dump(existing, f, indent=2)
    except OSError as e:
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
        return True

    handler.send_response(200)
    handler.send_header('Content-type', 'application/json')
    handler.end_headers()
    handler.wfile.write(json.dumps({"status": "ok"}).encode('utf-8'))
    return True


# ───────────────────────────────────────────────────────────────────
# POST /api/upload_image
# ───────────────────────────────────────────────────────────────────

def _post_upload_image(handler):
    """Upload base64-encoded image to attachments directory."""
    try:
        content_length = int(handler.headers['Content-Length'])

        if content_length > state.max_image_size:
            handler.send_response(413)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "File too large. Max 5MB."}).encode('utf-8'))
            return True

        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8'))

        image_data = data.get('image')
        filename = data.get('filename', 'image.png')

        if not image_data:
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "No image data provided"}).encode('utf-8'))
            return True

        ext = os.path.splitext(filename)[1].lower()
        if state.allowed_extensions and ext not in state.allowed_extensions:
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": f"Invalid file type. Allowed: {', '.join(state.allowed_extensions)}"}).encode('utf-8'))
            return True

        try:
            if ',' in image_data:
                image_data = image_data.split(',')[1]
            image_bytes = base64.b64decode(image_data)
        except Exception:
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "Invalid base64 data"}).encode('utf-8'))
            return True

        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        unique_id = str(uuid.uuid4())[:8]
        safe_filename = f"{timestamp}_{unique_id}{ext}"
        file_path = os.path.join(state.attachments_dir, safe_filename)

        with open(file_path, 'wb') as f:
            f.write(image_bytes)

        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({
            "status": "uploaded",
            "path": file_path.replace('\\', '/'),
            "filename": filename,
            "size": len(image_bytes)
        }).encode('utf-8'))

    except Exception as e:
        print(f"Error uploading image: {e}")
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
    return True


# ───────────────────────────────────────────────────────────────────
# POST /api/snapshot
# ───────────────────────────────────────────────────────────────────

def _post_snapshot(handler):
    """Create a snapshot of a file before editing."""
    try:
        content_length = int(handler.headers['Content-Length'])
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8'))

        file_path = data.get('file_path')
        description = data.get('description', 'Manual snapshot')

        if not file_path or not os.path.exists(file_path):
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "File not found"}).encode('utf-8'))
            return True

        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        snap_id = f"snap_{str(uuid.uuid4())[:8]}"
        filename = os.path.basename(file_path)
        backup_filename = f"{timestamp}_{filename}.backup"
        backup_path = os.path.join(state.snapshots_dir, backup_filename)

        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        with open(backup_path, 'w', encoding='utf-8') as f:
            f.write(content)

        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({
            "status": "snapshot_created",
            "snapshot_id": snap_id,
            "backup_path": backup_path,
            "file": file_path,
            "description": description,
            "timestamp": datetime.now().isoformat()
        }).encode('utf-8'))

    except Exception as e:
        print(f"Error creating snapshot: {e}")
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
    return True


# ───────────────────────────────────────────────────────────────────
# POST /api/track_edit
# ───────────────────────────────────────────────────────────────────

def _post_track_edit(handler):
    """Track file edits for revert functionality — adds edit to last AI message."""
    try:
        content_length = int(handler.headers['Content-Length'])
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8'))

        chat_file = data.get('chat', 'default.json')
        file_path = data.get('file')
        old_string = data.get('old_string', '')
        new_string = data.get('new_string', '')

        chat_file = os.path.basename(chat_file)
        if not chat_file.endswith('.json'):
            chat_file += '.json'
        chat_path = os.path.join(state.chats_dir, chat_file)

        if not os.path.exists(chat_path):
            handler.send_response(404)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "Chat not found"}).encode('utf-8'))
            return True

        with _acquire_chat_lock(chat_path):
            chat_uuid, history = load_chat_messages(chat_path)

            # Find last AI message index (search backwards)
            last_ai_idx = -1
            for i in range(len(history) - 1, -1, -1):
                sender = history[i].get('sender', '')
                if sender not in ['User', 'System']:
                    last_ai_idx = i
                    break

            if last_ai_idx >= 0:
                if 'edits' not in history[last_ai_idx]:
                    history[last_ai_idx]['edits'] = []

                history[last_ai_idx]['edits'].append({
                    'file': file_path,
                    'old_string': old_string,
                    'new_string': new_string
                })

                save_chat_messages(chat_path, chat_uuid, history)

                print(f"[TRACK_EDIT] Added edit for {file_path} to message {last_ai_idx}")

                handler.send_response(200)
                handler.send_header('Content-type', 'application/json')
                handler.end_headers()
                handler.wfile.write(json.dumps({
                    "status": "tracked",
                    "file": file_path,
                    "message_index": last_ai_idx
                }).encode('utf-8'))
            else:
                handler.send_response(400)
                handler.send_header('Content-type', 'application/json')
                handler.end_headers()
                handler.wfile.write(json.dumps({"error": "No AI message found to track edit"}).encode('utf-8'))

    except Exception as e:
        print(f"Error tracking edit: {e}")
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
    return True

