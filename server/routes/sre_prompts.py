"""
T7.2 Route Handlers — SRE Prompts

Handles: /api/sre-prompts/list, /api/sre-prompts/get,
         /api/sre-prompts/save, /api/sre-prompts/delete,
         /api/sre-prompts/select

5 POST endpoints
"""

import json
import re
from pathlib import Path

from server.routes.shared_state import state


# ═══════════════════════════════════════════════════════════════════
# GET handler (SRE prompts also served via GET dispatch)
# ═══════════════════════════════════════════════════════════════════

def handle_get(handler, path, query):
    """Handle GET requests for SRE prompt endpoints.
    Returns True if handled, False to fall through."""
    if path == '/api/sre-prompts/list':
        return _post_sre_prompts_list(handler)
    return False


# ═══════════════════════════════════════════════════════════════════
# POST handler
# ═══════════════════════════════════════════════════════════════════

def handle_post(handler, path):
    """Handle POST requests for SRE prompt endpoints.
    Returns True if handled, False to fall through."""
    if path == '/api/sre-prompts/list':
        return _post_sre_prompts_list(handler)
    elif path == '/api/sre-prompts/get':
        return _post_sre_prompts_get(handler)
    elif path == '/api/sre-prompts/save':
        return _post_sre_prompts_save(handler)
    elif path == '/api/sre-prompts/delete':
        return _post_sre_prompts_delete(handler)
    elif path == '/api/sre-prompts/select':
        return _post_sre_prompts_select(handler)
    return False


# ───────────────────────────────────────────────────────────────────
# POST /api/sre-prompts/list
# ───────────────────────────────────────────────────────────────────

def _post_sre_prompts_list(handler):
    """Returns list of available SRE prompts (GLOBAL, not per-project)."""
    try:
        prompts_dir = Path(state.asset_root) / '.pinpals' / 'sre_prompts'
        prompts_dir.mkdir(parents=True, exist_ok=True)

        prompts = []
        for f in prompts_dir.glob('*.txt'):
            prompts.append({
                'name': f.stem,
                'is_default': f.stem.startswith('default-'),
                'path': str(f)
            })

        settings_path = Path(state.asset_root) / '.pinpals' / 'settings.json'
        selected = 'default-1'
        if settings_path.exists():
            try:
                settings = json.loads(settings_path.read_text())
                selected = settings.get('selected_sre_prompt', 'default-1')
            except Exception:
                pass

        print(f"[SRE Prompts] Listing prompts from: {prompts_dir}")
        print(f"[SRE Prompts] Found {len(prompts)} prompts: {[p['name'] for p in prompts]}")
        print(f"[SRE Prompts] Selected: {selected}")

        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({
            'prompts': prompts,
            'selected': selected
        }).encode('utf-8'))
        return True

    except Exception as e:
        print(f"[SRE Prompts] List error: {e}")
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
        return True


# ───────────────────────────────────────────────────────────────────
# POST /api/sre-prompts/get
# ───────────────────────────────────────────────────────────────────

def _post_sre_prompts_get(handler):
    """Get content of a specific prompt (GLOBAL, not per-project)."""
    try:
        content_length = int(handler.headers.get('Content-Length', 0))
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8')) if post_data else {}

        prompt_name = data.get('name', 'default-1')
        prompts_dir = Path(state.asset_root) / '.pinpals' / 'sre_prompts'
        prompt_path = prompts_dir / f"{prompt_name}.txt"

        print(f"[SRE Prompts] Getting prompt: {prompt_name}")
        print(f"[SRE Prompts] Looking at: {prompt_path}")
        print(f"[SRE Prompts] Exists: {prompt_path.exists()}")

        content = prompt_path.read_text(encoding='utf-8') if prompt_path.exists() else ""
        if not prompt_path.exists():
            print(f"[SRE Prompts] File not found!")

        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({
            'name': prompt_name,
            'content': content,
            'is_default': prompt_name.startswith('default-')
        }).encode('utf-8'))
        return True

    except Exception as e:
        print(f"[SRE Prompts] Get error: {e}")
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
        return True


# ───────────────────────────────────────────────────────────────────
# POST /api/sre-prompts/save
# ───────────────────────────────────────────────────────────────────

def _post_sre_prompts_save(handler):
    """Save a custom prompt (CANNOT SAVE TO default-*)."""
    try:
        content_length = int(handler.headers.get('Content-Length', 0))
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8')) if post_data else {}

        prompt_name = data.get('name', '')
        content = data.get('content', '')

        if prompt_name.startswith('default-'):
            handler.send_response(403)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({
                "error": "Cannot modify default prompts. Create a new prompt instead."
            }).encode('utf-8'))
            return True

        if not prompt_name:
            raise ValueError("Prompt name required")

        prompt_name = re.sub(r'[^a-zA-Z0-9_-]', '', prompt_name)

        prompts_dir = Path(state.asset_root) / '.pinpals' / 'sre_prompts'
        prompts_dir.mkdir(parents=True, exist_ok=True)
        prompt_path = prompts_dir / f"{prompt_name}.txt"

        prompt_path.write_text(content, encoding='utf-8')

        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"success": True, "name": prompt_name}).encode('utf-8'))
        return True

    except Exception as e:
        print(f"[SRE Prompts] Save error: {e}")
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
        return True


# ───────────────────────────────────────────────────────────────────
# POST /api/sre-prompts/delete
# ───────────────────────────────────────────────────────────────────

def _post_sre_prompts_delete(handler):
    """Delete a custom prompt (CANNOT DELETE default-*)."""
    try:
        content_length = int(handler.headers.get('Content-Length', 0))
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8')) if post_data else {}

        prompt_name = data.get('name', '')

        if prompt_name.startswith('default-'):
            handler.send_response(403)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({
                "error": "Cannot delete default prompts."
            }).encode('utf-8'))
            return True

        prompts_dir = Path(state.asset_root) / '.pinpals' / 'sre_prompts'
        prompt_path = prompts_dir / f"{prompt_name}.txt"

        if prompt_path.exists():
            prompt_path.unlink()

        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"success": True}).encode('utf-8'))
        return True

    except Exception as e:
        print(f"[SRE Prompts] Delete error: {e}")
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
        return True


# ───────────────────────────────────────────────────────────────────
# POST /api/sre-prompts/select
# ───────────────────────────────────────────────────────────────────

def _post_sre_prompts_select(handler):
    """Set the active SRE prompt."""
    try:
        content_length = int(handler.headers.get('Content-Length', 0))
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8')) if post_data else {}

        prompt_name = data.get('name', 'default-1')

        pinpals_dir = Path(state.asset_root) / '.pinpals'
        pinpals_dir.mkdir(parents=True, exist_ok=True)
        settings_path = pinpals_dir / 'settings.json'

        settings = {}
        if settings_path.exists():
            try:
                settings = json.loads(settings_path.read_text())
            except Exception:
                pass

        settings['selected_sre_prompt'] = prompt_name
        settings_path.write_text(json.dumps(settings, indent=2))

        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"success": True, "selected": prompt_name}).encode('utf-8'))
        return True

    except Exception as e:
        print(f"[SRE Prompts] Select error: {e}")
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
        return True
