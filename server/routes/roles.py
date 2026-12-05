"""
T7.2 Route Handlers — Roles Management

Handles: /api/roles, /api/roles/prompt, /api/roles/audit,
         /api/roles/manage, /api/roles/active
"""

import json
from urllib.parse import urlparse, parse_qs

from server.routes.shared_state import state
from server.routes.handler_utils import send_json_response, send_json_error, read_json_body


# ═══════════════════════════════════════════════════════════════════
# GET handlers
# ═══════════════════════════════════════════════════════════════════

def handle_get(handler, path, query):
    """Handle GET requests for roles endpoints.
    Returns True if handled, False to fall through."""
    if path == '/api/roles':
        return _get_roles(handler, query)
    elif path.startswith('/api/roles/prompt'):
        return _get_roles_prompt(handler, query)
    elif path == '/api/roles/audit':
        return _get_roles_audit(handler)
    return False


def _get_roles(handler, query):
    """GET /api/roles — List all roles."""
    try:
        agent_manager = state.get_agent_manager(state.relay_dir)
        include_disabled = query.get('include_disabled', ['false'])[0].lower() == 'true'
        roles = agent_manager.list_roles(include_disabled=include_disabled)
        active_role_id = agent_manager._roster.get('active_role_id', 'default')

        # persona c2a/c2b: ``library`` is THE role list -- the files (built-in, yours, this
        # project's) and, until the move brings them in, the old store's roles no file has
        # (persona/role_catalogue.py). Settings > Roles, the Persona panel and the
        # role selectors (the model card's, the mode hub's) read it; ``roles`` (roles.json)
        # stays for the older readers of this route.
        from server.engine_rebuild.persona import migrate, role_catalogue
        getter = getattr(state, "get_active_project_root", None)
        project_root = getter() if callable(getter) else (state.active_project_root or None)
        every = role_catalogue.entries(state.relay_dir, project_root, include_off=True)
        send_json_response(handler, {
            "roles": roles,
            "active_role_id": active_role_id,
            # c2b fix2: a role switched off is left out of ``library`` (the pickers); Settings >
            # Roles lists it from ``library_off``, Off with its switch
            "library": [e for e in every if e["enabled"]],
            "library_off": [e for e in every if not e["enabled"]],
            "builtin_words": role_catalogue.BUILTIN_WORDS,
            "move_state": migrate.status(state.relay_dir).get("state", "not_started"),
            "chats_using": role_catalogue.chats_using(getattr(state, "chats_dir", "") or ""),
            "looks": role_catalogue.looks(),   # fix1: the icon and colour pickers' choices
        })
    except Exception as e:
        print(f"Error listing roles: {e}")
        send_json_error(handler, str(e))
    return True


def _get_roles_prompt(handler, query):
    """GET /api/roles/prompt — Read prompt content for a role."""
    try:
        role_id = query.get('role_id', [None])[0]

        if not role_id:
            send_json_error(handler, "role_id query parameter is required", status=400)
            return True

        agent_manager = state.get_agent_manager(state.relay_dir)
        success, content, source = agent_manager.get_role_prompt(role_id)

        status_code = 200 if success else 404
        handler.send_response(status_code)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({
            "ok": success,
            "role_id": role_id,
            "content": content,
            "source": source
        }).encode('utf-8'))
    except Exception as e:
        print(f"Error reading role prompt: {e}")
        send_json_error(handler, str(e))
    return True


def _get_roles_audit(handler):
    """GET /api/roles/audit — Read role audit log."""
    try:
        agent_manager = state.get_agent_manager(state.relay_dir)
        entries = agent_manager.get_role_audit(limit=50)

        send_json_response(handler, {
            "ok": True,
            "entries": entries
        })
    except Exception as e:
        print(f"Error reading role audit: {e}")
        send_json_error(handler, str(e))
    return True


# ═══════════════════════════════════════════════════════════════════
# POST handlers
# ═══════════════════════════════════════════════════════════════════

def handle_post(handler, path):
    """Handle POST requests for roles endpoints.
    Returns True if handled, False to fall through."""
    if path == '/api/roles/active':
        return _post_roles_active(handler)
    elif path == '/api/roles/manage':
        return _post_roles_manage(handler)
    elif path == '/api/roles/prompt':
        return _post_roles_prompt(handler)
    return False


def _post_roles_active(handler):
    """POST /api/roles/active — Set active role."""
    try:
        data = read_json_body(handler)
        if data is None:
            return True

        role_id = data.get('role_id')
        if not role_id:
            send_json_error(handler, "Missing role_id", status=400)
            return True

        agent_manager = state.get_agent_manager(state.relay_dir)
        if agent_manager.set_active_role(role_id):
            send_json_response(handler, {"status": "success", "active_role_id": role_id})
        else:
            send_json_response(handler, {"error": f"Role '{role_id}' not found"}, status=404)
    except Exception as e:
        print(f"Error setting active role: {e}")
        send_json_error(handler, str(e))
    return True


def _post_roles_manage(handler):
    """POST /api/roles/manage — Add, update, or delete a role.
    Rejects AI-actor mutations (must go through role_write tool).
    """
    try:
        data = read_json_body(handler)
        if data is None:
            return True

        # Phase 20: Reject AI-actor mutations (must go through role_write tool)
        actor = data.get('actor', 'user')
        if actor == 'ai':
            handler.send_response(403)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({
                "error": "AI role mutations must go through the role_write tool with user approval"
            }).encode('utf-8'))
            return True

        action = data.get('action', 'add')  # add, update, delete
        role_id = data.get('role_id')
        role_data = data.get('role', {})

        agent_manager = state.get_agent_manager(state.relay_dir)

        role_reset_models = []
        if action == 'add':
            success, msg = agent_manager.add_role(role_id, role_data)
        elif action == 'update':
            success, msg = agent_manager.update_role(role_id, role_data)
        elif action == 'delete':
            # Snapshot which agents held this role before deletion so we can
            # surface the affected display names to the frontend modal.
            # delete_role() calls reset_orphaned_role_assignments() internally,
            # so by the time it returns, the affected agents' role_id has
            # already been flipped to 'default' -- we can't query post-hoc.
            try:
                pre_roster = agent_manager._roster.get('agents', [])
                role_reset_models = [
                    (a.get('name') or a.get('id') or 'unknown')
                    for a in pre_roster
                    if a.get('role_id') == role_id
                ]
            except Exception:
                role_reset_models = []
            success, msg = agent_manager.delete_role(role_id, actor=actor)
            if not success:
                role_reset_models = []
        else:
            success, msg = False, f"Unknown action: {action}"

        if success and action == 'add':
            # persona c2b: after the move, a role added here (a tab still showing the old
            # screen) is brought into the role files at once (persona/migrate.py).
            from server.engine_rebuild.persona import migrate
            migrate.bring_new_roles(state.relay_dir)
        if success:
            payload = {"status": "success", "message": msg}
            if role_reset_models:
                payload["role_reset_models"] = role_reset_models
            send_json_response(handler, payload)
        else:
            send_json_response(handler, {"error": msg}, status=400)
    except Exception as e:
        print(f"Error managing role: {e}")
        send_json_error(handler, str(e))
    return True


def _post_roles_prompt(handler):
    """POST /api/roles/prompt — Update prompt content for a role.
    Rejects AI-actor mutations.
    """
    try:
        data = read_json_body(handler)
        if data is None:
            return True

        actor = data.get('actor', 'user')
        if actor == 'ai':
            handler.send_response(403)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({
                "error": "AI prompt edits must go through the role_write tool"
            }).encode('utf-8'))
            return True

        role_id = data.get('role_id')
        content = data.get('content', '')

        if not role_id:
            send_json_error(handler, "role_id is required", status=400)
            return True

        agent_manager = state.get_agent_manager(state.relay_dir)
        success, msg = agent_manager.save_role_prompt(role_id, content, actor=actor)

        status_code = 200 if success else 400
        handler.send_response(status_code)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        result = {"status": "success", "message": msg} if success else {"error": msg}
        handler.wfile.write(json.dumps(result).encode('utf-8'))
    except Exception as e:
        print(f"Error saving role prompt: {e}")
        send_json_error(handler, str(e))
    return True
